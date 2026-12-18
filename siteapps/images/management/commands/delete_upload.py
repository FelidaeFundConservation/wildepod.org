# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Permanently delete one upload, its images and everything hanging off them.

    python manage.py delete_upload --upload_id=<uuid> --settings=config.settings.prod
    python manage.py delete_upload --upload_id=<uuid> --confirm --settings=config.settings.prod

Without --confirm this is a dry run: it only reads, and prints what would be deleted.

Only an upload that has already been soft deleted (from the upload page) can be removed, so
the usual route stays the reversible one and this is the last step after it.

What is deleted: the upload row, its images, their bounding boxes and the annotations, votes
and queue memberships that cascade from them. All of it happens in one transaction.

What is NOT deleted:
  - The upload's django-simple-history rows. They stay as the audit trail, and gain a final
    "deleted" entry.
  - Thumbnails in Google Cloud Storage. They are named by Dropbox content hash, so another
    image (or staging, which shares the prod bucket) can be using the same file.
  - The original photos in the upload's Dropbox folder.
"""

import uuid
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models.deletion import Collector, ProtectedError, RestrictedError


class Command(BaseCommand):
    help = "Permanently delete a soft-deleted upload and its images. Dry run unless --confirm."

    def add_arguments(self, parser):
        parser.add_argument("--upload_id", required=True, type=str, help="The id of the upload.")
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Actually delete. Without it the command only reports what it would delete.",
        )

    def handle(self, *args, **options):
        from images.models import Upload

        upload_id = options["upload_id"]
        try:
            upload = Upload.objects.select_related("camera_station").get(id=uuid.UUID(upload_id))
        except (ValueError, Upload.DoesNotExist):
            raise CommandError(f"No upload with id {upload_id}.")

        self.stdout.write(
            f"Upload {upload.id}\n"
            f"  folder:         {upload.dropbox_folder_name}\n"
            f"  station:        {upload.camera_station.station_id}\n"
            f"  date retrieved: {upload.date_retrieved:%Y-%m-%d}\n"
            f"  created:        {upload.created:%Y-%m-%d}\n"
            f"  soft deleted:   {upload.deleted}"
        )

        if not upload.deleted:
            raise CommandError(
                "This upload is not soft deleted. Delete it from the upload page first, then run this again."
            )

        counts = self._collect(upload)
        self.stdout.write("Would delete:" if not options["confirm"] else "Deleting:")
        for label, count in sorted(counts.items()):
            self.stdout.write(f"  {count:>7}  {label}")

        if not options["confirm"]:
            self.stdout.write(self.style.WARNING("Dry run: nothing was deleted. Pass --confirm to delete."))
            return

        with transaction.atomic():
            upload = Upload.objects.select_for_update().get(id=upload.id)
            # Images first: Image.upload is PROTECT, so the upload can only go once they have.
            upload.images.all().delete()
            upload.delete()

        self.stdout.write(self.style.SUCCESS(f"Deleted upload {upload_id}."))

    def _collect(self, upload):
        """Count every row that deleting the upload's images, then the upload, would remove.

        Uses the same Collector that delete() does, so it finds the cascades (and anything
        PROTECT that would block them) without writing anything. Images are the only thing
        that points at an upload, so the upload itself adds just its own row.
        """
        collector = Collector(using=DEFAULT_DB_ALIAS)
        try:
            collector.collect(upload.images.all())
        except (ProtectedError, RestrictedError) as e:
            blockers = Counter(obj._meta.label for obj in e.args[1])
            raise CommandError(f"Deleting would be blocked by: {dict(blockers)}") from e

        counts = Counter()
        for model, instances in collector.data.items():
            counts[model._meta.label] += len(instances)
        for qs in collector.fast_deletes:
            counts[qs.model._meta.label] += qs.count()
        counts[upload._meta.label] += 1
        return counts
