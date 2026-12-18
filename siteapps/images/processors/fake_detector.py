# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Made-up detections for local development (DETECTOR_BACKEND "fake", config.settings.local only).

Stands in for MegaDetector and the species model on Cloud Run, so uploads can be processed end to
end on a laptop. Nothing here looks at the picture: each image gets a scene picked from its
content hash, so the same file always gets the same boxes and species, and a folder of images gets
a spread of blanks, animals, people and vehicles to annotate.

The results have the shapes the real services return and go through the same code that saves
those, under their own bot ("FakeDetector"), so fake boxes are never mistaken for MegaDetector's.
"""

import hashlib
import random

FAKE_BOT_NAME = "FakeDetector"
FAKE_BOT_VERSION = "local"
# Matches the MegaDetector bot seed_local_data creates, so some fake boxes fall below it.
FAKE_BOT_THRESHOLD = 0.2

# MegaDetector's category ids, as images.processors.image.MEGADETECTOR_LABEL_MAP reads them.
ANIMAL, PERSON, VEHICLE = "1", "2", "3"

# Labels the species model returns for animals. Puma and Bobcat set Image.has_cats.
FAKE_ANIMAL_SPECIES = ["Puma", "Bobcat", "Mule deer", "Coyote", "Gray fox", "Black bear", "Raccoon"]

# (weight, what is in the picture)
SCENES = [
    (25, "blank"),
    (45, "one animal"),
    (10, "two animals"),
    (12, "person"),
    (8, "vehicle"),
]


def _scene(image):
    """The image's repeatable scene and the random generator its details are drawn from."""
    key = image.dropbox_content_hash or str(image.id)
    rng = random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:16], 16))
    scene = rng.choices([name for _, name in SCENES], weights=[weight for weight, _ in SCENES])[0]
    return scene, rng


def _box(rng):
    w = round(rng.uniform(0.08, 0.4), 4)
    h = round(rng.uniform(0.08, 0.4), 4)
    x = round(rng.uniform(0, 1 - w), 4)
    y = round(rng.uniform(0, 1 - h), 4)
    return [x, y, w, h]


def _confidence(rng):
    # Mostly confident, sometimes not: about one box in eight falls below the bot's threshold.
    return round(rng.uniform(0.05, 0.2) if rng.random() < 0.125 else rng.uniform(0.3, 0.98), 3)


def fake_megadetector_result(image):
    """What MegaDetector's "annotation" field would hold for this image."""
    scene, rng = _scene(image)
    categories = {
        "blank": [],
        "one animal": [ANIMAL],
        "two animals": [ANIMAL, ANIMAL],
        "person": [PERSON],
        "vehicle": [VEHICLE],
    }[scene]
    return {
        "detections": [{"category": category, "conf": _confidence(rng), "bbox": _box(rng)} for category in categories]
    }


def fake_species_classes(image):
    """What the species model's "classes" field would hold for this image."""
    scene, rng = _scene(image)
    if scene == "blank":
        return []
    if scene == "person":
        return ["Human"]
    if scene == "vehicle":
        return ["Vehicle"]
    # Drawn from its own generator so the species does not depend on how the boxes were drawn.
    species_rng = random.Random(rng.random())
    if species_rng.random() < 0.1:
        return ["Unknown"]
    return [species_rng.choice(FAKE_ANIMAL_SPECIES)]
