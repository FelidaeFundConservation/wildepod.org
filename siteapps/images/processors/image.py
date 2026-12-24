# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

import logging
import os
import threading
from io import BytesIO

import dropbox
import google.auth.transport.requests
import google.oauth2.id_token
import requests
from django.conf import settings
from django.core.files.storage import default_storage
from django.db.models import F, Q
from images.models import Annotator, Bot, BoundingBox, Category, Image
from images.processors.annotation import auto_approve_single_human
from images.processors.fake_detector import (
    FAKE_BOT_NAME,
    FAKE_BOT_THRESHOLD,
    FAKE_BOT_VERSION,
    fake_megadetector_result,
    fake_species_classes,
)
from images.utils.dropbox_client import create_dropbox_client
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

# Dropbox client is now created on-demand via create_dropbox_client() function
# imported from processors module

# Thumbnails go to whatever DEFAULT_FILE_STORAGE the settings pick: the GCS bucket in the
# cloud (MediaRootGoogleCloudStorage), the local media/ folder for config.settings.local.
storage = default_storage

# Retry strategy for calling megadetector cloud function
md_retry_strategy = Retry(
    total=5,
    # Setting allowed methods to false will retry on all methods
    # https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html?highlight=retry#urllib3.util.Retry
    allowed_methods=False,
    status_forcelist=[400, 408, 429, 500, 502, 503, 504],
    # Since the cloud function is slow, backoff is set to a large value
    # 120 should give values of 1min, 2mins, 4mins, 8mins and 16mins
    backoff_factor=120,
)
adapter = HTTPAdapter(max_retries=md_retry_strategy)
http = requests.Session()
http.mount("https://", adapter)
http.mount("http://", adapter)

MEGADETECTOR_LABEL_MAP = {"1": "animal", "2": "person", "3": "vehicle"}


def has_bbox_above_confidence_threshold(image):
    return image.boundingbox_set.filter(
        ~Q(validity__in=["INVALID", None]), image=image, confidence__gte=F("confidence_threshold")
    ).exists()


# Function to save the thumbnails of the image
# This function is run for every valid image uploaded into dropbox
def add_thumbnail(image: Image, dbx=None):
    """Function to retrieve thumbnails from dropbox and save it into media storage for serving

    Returns the full storage url
    """
    if dbx is None:
        dbx = create_dropbox_client()

    if dbx is None:
        logging.warning("Dropbox client not configured, skipping thumbnail retrieval")
        return

    logging.info("Retrieving thumbnail from dropbox..")
    # TODO: Handle error or Rollback on failure
    # Get a 1024x1024 thumbnail from dropbox.
    # This resolution should also work well for most ML models trained on top of resnet etc.
    metadata, response = dbx.files_get_thumbnail_v2(
        dropbox.files.PathOrLink(tag="path", value=image.dropbox_file_path),
        format=dropbox.files.ThumbnailFormat("jpeg", None),
        size=dropbox.files.ThumbnailSize("w1024h768", None),
        mode=dropbox.files.ThumbnailMode("bestfit", None),
    )
    logging.info("Successfully retrieved thumbnail from dropbox.")

    # Convert image binary to bytestream
    img_bytes = BytesIO(response.content)
    logging.info("Successfully converted thumbnail binary to bytestream.")

    target_path = f"thumbnails/1024/{image.dropbox_content_hash}.jpg"
    try:
        gcloud_path = storage.save(target_path, img_bytes)
        logging.info("Successfully saved thumbnail to media storage.")
        image.thumbnail_gcloud_path = gcloud_path
        # Save the image
        image.save()
        logging.info("Successfully saved image object to database.")
    except Exception as e:
        logging.error(f"Error saving thumbnail to media storage: {e}")
        return


# process_upload runs up to MAX_THREADS_FOR_IMAGE_PROCESSING images at once, and on a fresh database
# they all reach the fake bot's first lookup together. Annotator has no unique constraint, so
# unguarded get_or_create calls could each insert one, and every lookup after that would raise
# MultipleObjectsReturned. Local settings run in one process, so a lock is enough.
_fake_annotator_lock = threading.Lock()


def get_fake_bot_annotator():
    """The FakeDetector bot and its annotator, created on first use."""
    with _fake_annotator_lock:
        bot, _ = Bot.objects.get_or_create(
            name=FAKE_BOT_NAME,
            version=FAKE_BOT_VERSION,
            defaults={"task_type": "Object Detection", "threshold": FAKE_BOT_THRESHOLD, "model_api_url": ""},
        )
        # The oldest, should duplicates exist from before this lock (or from another process).
        annotator = Annotator.objects.filter(type="bot", bot=bot).order_by("created").first()
        if annotator is None:
            annotator = Annotator.objects.create(type="bot", bot=bot)
    return bot, annotator


def run_fake_inference(image: Image, species: bool = False):
    """run_model_inference() with made-up results, for DETECTOR_BACKEND "fake" (local only)."""
    bot, annotator = get_fake_bot_annotator()

    if species:
        detections = fake_species_classes(image)
        logging.info(f"Fake species detector: {detections}")
        return detections

    result = fake_megadetector_result(image)
    logging.info(f"Fake detector: {len(result['detections'])} objects detected")
    save_bounding_boxes(image=image, result=result, bot=bot, annotator=annotator)


def run_model_inference(image: Image, species: bool = False):
    """Function to add bounding boxes to an image using MegaDetector's object detection model"""
    if settings.DETECTOR_BACKEND == "fake":
        return run_fake_inference(image, species=species)

    # TODO: Handle error or Rollback on failure
    # Run MegaDetector on each image and create the relevant annotation objects
    # TODO: Probably a better way to handle this. Hardcoded for now. Might not even need a model/record for this
    try:
        bot = Bot.objects.get(name="MegaDetector", version="v5a.0.0")
        logging.info("Megadetector v5a.0.0 object detection bot already exists. Successfully retrieved.")
    except Bot.DoesNotExist:
        # create() returns the object, not a (object, created) pair -- unpacking it raised
        # "cannot unpack non-iterable Bot object", so this branch failed every time it ran.
        # It only runs when the MegaDetector row is missing, which is why it survived: any
        # environment that already had the row never reached it.
        bot = Bot.objects.create(
            name="MegaDetector",
            version="v5a.0.0",
            task_type="Object Detection",
            model_api_url=f"{settings.MEGADETECTOR_URL}/annotate/",
        )
        logging.info("Megadetector v5a.0.0 object detection bot successfully created")

    annotator, created = Annotator.objects.get_or_create(type="bot", bot=bot)
    if created:
        logging.info("Megadetector annotator object successfully created")
    else:
        logging.info("Megadetector annotator object already exists. Successfully retrieved.")

    # MEDIA_URL is the public bucket URL in the cloud, so this is the same URL the detector always
    # received. Locally it is a relative /media/ path, which the cloud detector cannot fetch.
    image_url = f"{settings.MEDIA_URL}{image.thumbnail_gcloud_path}"

    # TODO: Gate cloud run behind auth & enable this over ungated calls
    # This is to prevent abuse of the API. Right now, the url obfuscation provides some protection

    # Currently there are issues with getting the id token and it is unclear why.
    # As a work around, at least in local mode, the ID token is simply yanked out from the env
    # export ID_TOKEN="$(gcloud auth print-identity-token -q)"
    if settings.DEBUG:
        id_token = os.environ.get("ID_TOKEN")
    else:
        # This is specifically to call the Megadetector API on Cloud Run that has auth gating.
        auth_req = google.auth.transport.requests.Request()

        if species:
            url = settings.SPECIES_DETECTOR_URL
        else:
            url = settings.MEGADETECTOR_URL

        id_token = google.oauth2.id_token.fetch_id_token(auth_req, url)

    # Check whether to detect category/bboxes or species
    if species:
        logging.info(f"Calling species detector on image with url - {image_url}")
        return detect_species(image=image, image_url=image_url, bot=bot, id_token=id_token, annotator=annotator)
    else:
        logging.info(f"Calling MegaDetector on image with url - {image_url}")
        add_bounding_boxes(image=image, image_url=image_url, bot=bot, id_token=id_token, annotator=annotator)


def detect_species(image: Image, image_url: str, bot: Bot, id_token: str, annotator: Annotator):
    logging.info("Sending POST request to species cloud run...")
    response = http.post(
        settings.SPECIES_DETECTOR_URL,
        json={
            "image": image_url,
            "detection_threshold": bot.threshold,
        },
        headers={"Authorization": f"Bearer {id_token}"},
        timeout=300,
    )
    if response.status_code == 200:
        detections = response.json()["classes"]
        logging.info(f"""Species detector cloud run call successful. {len(detections)} species classes detected""")

        return detections
    else:
        raise Exception(f"Species detector cloud run failed with status code: {response.status_code}")


def add_bounding_boxes(image: Image, image_url: str, bot: Bot, id_token: str, annotator: Annotator):
    response = http.post(
        bot.model_api_url,
        json={"image": image_url, "megadetector_version": bot.version, "detection_threshold": bot.threshold},
        headers={"Authorization": f"Bearer {id_token}"},
        timeout=300,
    )

    # Call the MegaDetector cloud function
    # There is a really high timeout here since the cloud function takes a while to start on first request
    # response = http.post(bot.model_api_url, json={"image": image_url, "megadetector_version": bot.version}, timeout=300)
    if response.status_code == 200:
        result = response.json()["annotation"]
        logging.info(f"""MegaDetector cloud run call successful. {len(result["detections"])} objects detected""")
    else:
        raise Exception(f"MegaDetector cloud run failed with status code: {response.status_code}")

    save_bounding_boxes(image=image, result=result, bot=bot, annotator=annotator)


def save_bounding_boxes(image: Image, result: dict, bot: Bot, annotator: Annotator):
    """Save MegaDetector's detections (its "annotation" field) as boxes and categories on the image."""
    # TODO: Investigate pros/cons of making these db operations an atomic transaction within django

    # For each detected bounding box, create a corresponding annotation object
    # Confidence for bounding box & category are the same for MegaDetector
    for i, detection in enumerate(result["detections"]):
        # Create a new annotation object
        bounding_box, created = BoundingBox.objects.get_or_create(
            image=image,
            confidence=detection["conf"],
            x=detection["bbox"][0],
            y=detection["bbox"][1],
            w=detection["bbox"][2],
            h=detection["bbox"][3],
            created_by=annotator,
            confidence_threshold=bot.threshold,
        )
        if created:
            logging.info(
                f"""Successfully created bounding box for object #{i+1} - {detection["category"]} (confidence - {detection["conf"]})"""
            )
        else:
            logging.info("Bounding box already exists. Successfully retrieved.")
        # Next, create a category annotation for it
        category, _ = Category.objects.get_or_create(
            bounding_box=bounding_box,
            name=MEGADETECTOR_LABEL_MAP[detection["category"]],
            created_by=annotator,
            confidence=detection["conf"],
        )

    # Set bbox-related pre-computed flags
    image.has_bbox_above_confidence_threshold = has_bbox_above_confidence_threshold(image)
    image.has_uncertain_bbox = image.boundingbox_set.filter(validity="UNCERTAIN").exists()
    image.save()

    logging.info("All bounding boxes created successfully.")


# Function to process an image
def process_image(image: Image, dbx=None):
    """Function to process an image and create relevant metadata"""
    if dbx is None:
        dbx = create_dropbox_client()

    # First, add a thumbnail to the image object if it doesn't already exist
    if not image.thumbnail_gcloud_path:
        add_thumbnail(image, dbx)

    if image.thumbnail_gcloud_path:
        try:
            # Next, add bounding boxes to the image object
            run_model_inference(image)

            # Then, detect species present in the image
            if not image.species_ai_detections:
                image.species_ai_detections = run_model_inference(image, species=True)

            image.processed = True
            image.use_precomputed_flags = True
            image.has_cats = "Puma" in image.species_ai_detections or "Bobcat" in image.species_ai_detections
            image.save()

            # Auto-complete images with a single high-confidence human bounding box so they are
            # never served to annotators. Runs after processed=True (category completion requires it).
            auto_approve_single_human(image)
        except Exception as e:
            logging.error(f"Error adding bounding boxes to image: {e}")
    else:
        logging.error("Thumbnail for image doesn't exist. Skipping..")

    # Return the status of the image processing
    return image.processed
    # Additional Species detection annotations go here.
