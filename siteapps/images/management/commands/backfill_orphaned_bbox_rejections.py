"""
One-off fix-forward command for images stuck unresolved because a rejected
bounding box's children were never voted on directly.

Before the fix to handle_bbox_deletions() (processors/annotation.py), a
volunteer rejecting a bogus/duplicate bounding box (by omitting it from
their submission) only recorded a vote on the bbox's own accepted_by /
rejected_by M2M -- it never touched the bbox's Category / Species / Activity
children. An orphaned child that nobody separately voted on sits at
UNCERTAIN forever (only its creator's implicit vote contributes to its
score), which blocks category_pipeline_complete -- and everything
downstream -- for the *whole image*, no matter how many votes the image's
real annotations have. See VOTING_LOGIC.md for the consensus model this
restores rather than bypasses.

This command finds bounding boxes that were rejected under the old
behavior (bbox.rejected_by non-empty) but whose Category / Species /
Activity children were never directly voted on (accepted_by and
rejected_by both empty), and retroactively casts the same reject votes
those bbox-rejecters gave onto the orphaned children -- exactly what
handle_bbox_deletions() now does going forward. It then re-runs
calculate*AnnotationFlags for every affected image so previously-stuck
images can resolve.

Idempotent: once a child has been voted on (or an image has no orphaned
rejected bboxes left) it's a no-op on re-run. Each image's votes and flag
recalculation are written in one transaction, so an interrupted run can be
re-run safely.

Usage:
    python manage.py backfill_orphaned_bbox_rejections --dry-run
    python manage.py backfill_orphaned_bbox_rejections
    python manage.py backfill_orphaned_bbox_rejections --image-id=<uuid>
    python manage.py backfill_orphaned_bbox_rejections --limit=500         # timed trial
    python manage.py backfill_orphaned_bbox_rejections --throttle=1.0      # go easy on the shared DB
"""

import time

from django.core.management.base import BaseCommand
from django.db import transaction
from images.models import Image
from images.processors.annotation import reject_children
from images.views.annotation import (
    calculateActivityAnnotationFlags,
    calculateCategoryAnnotationFlags,
    calculateSpeciesAnnotationFlags,
)


class Command(BaseCommand):
    help = "Fix images stuck unresolved because a rejected bbox's children were never voted on (pre-fix behavior)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report what would change without writing.")
        parser.add_argument("--batch-size", type=int, default=200, help="Images per batch. Default 200.")
        parser.add_argument("--image-id", type=str, help="Limit to a single image (for spot-checking).")
        parser.add_argument(
            "--verbose-bboxes", action="store_true", help="Log every fixed bbox, not just per-batch progress."
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Stop after fixing this many images (for a timed trial run). Default: no limit.",
        )
        parser.add_argument(
            "--throttle",
            type=float,
            default=0.0,
            help=(
                "After each batch, sleep for this multiple of the time the batch took, to leave the "
                "shared database room for live traffic. 1.0 keeps it busy at most about half the time. "
                "Default 0 (no pause)."
            ),
        )

    def handle(
        self,
        *args,
        dry_run=False,
        batch_size=200,
        image_id=None,
        verbose_bboxes=False,
        limit=None,
        throttle=0.0,
        **opts,
    ):
        if image_id:
            image_ids = [image_id]
        else:
            # Ordered so that runs, --limit trials and restarts walk the images in the same order.
            image_ids = list(
                Image.objects.filter(boundingbox__rejected_by__isnull=False)
                .values_list("id", flat=True)
                .distinct()
                .order_by("id")
            )
        self.stdout.write(f"Scanning {len(image_ids):,} image(s) with at least one rejected bounding box...")

        fixed_bboxes = 0
        touched_images = 0
        scanned_images = 0
        start_time = time.monotonic()

        for i in range(0, len(image_ids), batch_size):
            batch_start = time.monotonic()
            batch_image_ids = image_ids[i : i + batch_size]
            images = Image.objects.filter(id__in=batch_image_ids).prefetch_related(
                "boundingbox_set__category_set__accepted_by",
                "boundingbox_set__category_set__rejected_by",
                "boundingbox_set__species_set__accepted_by",
                "boundingbox_set__species_set__rejected_by",
                "boundingbox_set__activity_set__accepted_by",
                "boundingbox_set__activity_set__rejected_by",
                "boundingbox_set__rejected_by",
            )
            for image in images:
                if limit is not None and touched_images >= limit:
                    break
                fixes = self._orphaned_children_by_bbox(image)
                if not fixes:
                    continue

                fixed_bboxes += len(fixes)
                touched_images += 1
                if verbose_bboxes:
                    for bbox, orphaned_children, rejecters in fixes:
                        self.stdout.write(
                            f"  bbox {bbox.id} (image {image.id}): propagating {len(rejecters)} reject "
                            f"vote(s) onto {len(orphaned_children)} orphaned child annotation(s)"
                        )
                if not dry_run:
                    # One transaction per image: the reject votes and the flag recalculation
                    # land together or not at all. Without this, a dropped connection between
                    # the two left an image with its new votes but stale flags, and a re-run
                    # skipped it because its children no longer looked orphaned.
                    with transaction.atomic():
                        for _bbox, orphaned_children, rejecters in fixes:
                            reject_children(orphaned_children, rejecters)
                        calculateCategoryAnnotationFlags(image)
                        calculateSpeciesAnnotationFlags(image)
                        calculateActivityAnnotationFlags(image)
                        image.save()

            scanned_images += len(batch_image_ids)
            elapsed = time.monotonic() - start_time
            rate = scanned_images / elapsed if elapsed > 0 else 0
            self.stdout.write(
                f"  progress: {scanned_images:,}/{len(image_ids):,} images scanned "
                f"({rate:.0f}/sec, elapsed {elapsed:.0f}s) -- "
                f"{fixed_bboxes:,} bboxes / {touched_images:,} images fixed so far"
            )
            self.stdout.flush()

            if limit is not None and touched_images >= limit:
                self.stdout.write(f"Reached --limit of {limit:,} images.")
                break
            if throttle > 0 and not dry_run:
                time.sleep(throttle * (time.monotonic() - batch_start))

        verb = "Would touch" if dry_run else "Touched"
        self.stdout.write(
            self.style.SUCCESS(f"{verb} {fixed_bboxes:,} bounding boxes across {touched_images:,} images.")
        )
        if dry_run:
            self.stdout.write("Dry run -- no changes written. Re-run without --dry-run to apply.")

    @staticmethod
    def _orphaned_children_by_bbox(image):
        """
        For each rejected bbox on the image, the children nobody voted on directly, with the
        bbox's rejecters. Reads only from the prefetch cache: len(...all()) rather than
        .count(), which at prod scale (hundreds of thousands of rejected bboxes) would issue
        millions of extra queries.
        """
        fixes = []
        for bbox in image.boundingbox_set.all():
            rejecters = list(bbox.rejected_by.all())
            if not rejecters:
                continue
            orphaned_children = [
                child
                for children in (bbox.category_set.all(), bbox.species_set.all(), bbox.activity_set.all())
                for child in children
                if len(child.accepted_by.all()) == 0 and len(child.rejected_by.all()) == 0
            ]
            if orphaned_children:
                fixes.append((bbox, orphaned_children, rejecters))
        return fixes
