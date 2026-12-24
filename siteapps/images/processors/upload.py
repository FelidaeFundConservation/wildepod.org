# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

import concurrent.futures
import logging
import threading
import time
import uuid
from datetime import timedelta
from io import BytesIO
from itertools import islice
from urllib.parse import urlparse

import dropbox
import requests
from django.conf import settings
from django.core.files.storage import default_storage
from django.db import IntegrityError
from django.db.models import Q
from images.models import Image, Upload
from images.utils.dropbox_client import create_dropbox_client
from PIL import Image as PILImage

from .image import process_image

# Dropbox client is now created on-demand via create_dropbox_client() function
# Logging level for dropbox set when client is created
logging.getLogger("dropbox").setLevel(logging.WARNING)

# NOTE: Dropbox doesn't like this going too high.
# A workaround might be to get all file metadata separately with fewer threads
# and then hit cloud run with more threads.
# For now, this isn't critical since the processing is largely async
MAX_THREADS_FOR_IMAGE_PROCESSING = 10
MAX_THREADS_FOR_DROPBOX_API = 15

# How many readable "(1)", "(2)" ... names to offer before falling back to a unique suffix.
# Generous: a station legitimately retrieved several times in a day never comes close.
MAX_ORDINAL_SUFFIX = 25

# Total names to try before giving up. The margin over MAX_ORDINAL_SUFFIX is spent on
# unique-suffix candidates, which do not realistically collide, so exhausting this is an
# invariant failure rather than something a busy station can reach.
MAX_FOLDER_NAME_CANDIDATES = MAX_ORDINAL_SUFFIX + 5


def setup_dropbox_paths(upload_obj, data_sheet, dbx=None):
    from urllib.parse import quote

    if dbx is None:
        dbx = create_dropbox_client()

    if dbx is None:
        raise ValueError("Dropbox credentials not configured")

    # If the object is being created for the first time, create a Dropbox request url and populate relevant fields

    # Set the folder name
    # First auto-generate a foldername. Always lowercase since dropbox is case insensitive anyway
    upload_obj.dropbox_folder_name = (
        f"{upload_obj.date_retrieved.date()} - {upload_obj.camera_station.micro_site.macro_site.name} -"
        f" {upload_obj.camera_station.station_id}".lower()
    )

    # Settle on a folder that is free in the database *and* claimable in Dropbox, and create it.
    # Nothing below may point at or write into the folder until it is ours: the file request is a
    # live door into its destination, and clone_data_sheet() uploads with WriteMode.overwrite,
    # which would create the folder as a side effect and write into whatever is already there.
    upload_obj.dropbox_folder_name = reserve_dropbox_folder(upload_obj.dropbox_folder_name, dbx)
    upload_obj.dropbox_folder_path = f"/{upload_obj.dropbox_folder_name}"

    if upload_obj.upload_method == "E" and upload_obj._state.adding:
        # Now create a folder request. The path will always be relative to the app root.
        # The entire directory structure, for now, will be flat under the App directory
        response = dbx.file_requests_create(
            title=upload_obj.dropbox_folder_name, destination=upload_obj.dropbox_folder_path
        )
        # The response is a FileRequest object. Error handling/exceptions will be handled by the python package
        upload_obj.dropbox_request_id = response.id
        upload_obj.dropbox_request_url = response.url
        upload_obj.dropbox_request_open = response.is_open
    else:
        # Construct and encode the absolute dropbox url
        upload_obj.dropbox_direct_url = settings.DROPBOX_URL_PREFIX + quote(upload_obj.dropbox_folder_path, safe=":/")

    # Save a copy of the datasheet in dropbox
    if data_sheet:
        clone_data_sheet(data_sheet, upload_obj.data_sheet.name, upload_obj.dropbox_folder_name, dbx)


def candidate_dropbox_folder_names(base_name):
    """Yield `base_name`, `base_name (1)`, `base_name (2)` ... skipping any name an upload holds.

    `base_name` carries the retrieval date but not the time, and soft-deleted uploads keep their
    name forever, so collisions are routine rather than exceptional: a station checked twice in one
    day collides, and so does a volunteer who deletes a failed upload and starts over.

    This used to count the rows holding `base_name` and append that count, which only ever produced
    `(1)`. The first collision resolved, and every attempt after it was handed `(1)` again -- a name
    already taken. `dropbox_folder_name` and `dropbox_folder_path` are both unique and neither is a
    form field, so ModelForm.validate_unique() skips them and the clash surfaced as an unhandled
    IntegrityError, i.e. a Server Error on the volunteer's screen, permanently, for that station and
    date.

    These are candidates, not answers. A name free in the database can still be occupied in
    Dropbox, which is the other half of the same problem -- see reserve_dropbox_folder().

    Past MAX_ORDINAL_SUFFIX the numbering gives way to a unique suffix. Ordinals are the readable
    form and what anyone browsing Dropbox expects, but they are a finite supply that only ever
    shrinks: orphan folders from failed saves and folders left by hard-deleted rows are never
    reclaimed, by design. Running out would put a volunteer back where this branch started --
    an error they cannot clear, on one station and date, forever. A name nobody can read beats
    that, and it only appears once something is already wrong.
    """
    taken = set(
        Upload.objects.filter(
            Q(dropbox_folder_name=base_name) | Q(dropbox_folder_name__startswith=f"{base_name} (")
        ).values_list("dropbox_folder_name", flat=True)
    )

    if base_name not in taken:
        yield base_name

    for suffix in range(1, MAX_ORDINAL_SUFFIX + 1):
        candidate = f"{base_name} ({suffix})"
        if candidate not in taken:
            yield candidate

    while True:
        candidate = f"{base_name} ({uuid.uuid4().hex[:8]})"
        if candidate not in taken:
            logging.warning(
                f"Ran out of numbered Dropbox folder names for '{base_name}'. Falling back to"
                f" '{candidate}'. Orphaned folders are probably accumulating for this station"
                " and date."
            )
            yield candidate


def reserve_dropbox_folder(base_name, dbx, max_candidates=MAX_FOLDER_NAME_CANDIDATES):
    """Return the name of a folder that no upload row holds and that we have just created.

    An upload's folder name has to be free in two places nothing keeps in agreement. The database
    knows which names rows hold; Dropbox knows which folders exist. They disagree in both
    directions -- a row hard-deleted from the admin leaves its folder behind with the images still
    in it, and an attempt that failed before its row was written leaves a folder no row names.
    Asking only the database, then creating the folder and hoping, produced every folder-related
    failure on this path.

    So the database only proposes; Dropbox decides, by whether the folder can be created at all. A
    name it will not give us is not free, and the answer is the next candidate, not an error --
    failing there would leave the volunteer as stuck on that station and date as the duplicate-name
    bug did, which is the thing this is meant to fix. Names held by rows cost nothing here: the
    generator skips them without yielding, so only names Dropbox refuses consume the budget.

    Only a folder we created ourselves is ever used. Anything already at the path is left alone,
    whatever is or is not inside it. See claim_dropbox_folder() for why "it looks empty, so it is
    probably mine" is not good enough.
    """
    for candidate in islice(candidate_dropbox_folder_names(base_name), max_candidates):
        if claim_dropbox_folder(f"/{candidate}", dbx):
            return candidate

        logging.warning(f"Dropbox path /{candidate} is already occupied. Trying the next name.")

    # Unreachable short of Dropbox refusing every name, including the unique ones, which no
    # further name would fix either.
    raise ValueError(f"Could not find a free Dropbox folder for '{base_name}' in {max_candidates} attempts.")


def claim_dropbox_folder(folder_path, dbx):
    """Create `folder_path`. True if we created it; False if anything was already there.

    Nothing pre-existing is reused, and that is deliberate -- an earlier version of this reused a
    folder that was empty, on the reasoning that an empty folder is exactly what this call is
    trying to produce.

    Emptiness does not establish ownership. A file request is created before
    UploadCreateView.form_valid() saves the row, so an attempt that fails at the save leaves an
    *empty* folder with a live request still pointing into it, and a hard-deleted upload that never
    received images leaves the same thing behind with its URL in someone's browser history.
    Adopting either gives the new upload a folder that a second, unknown, still-open request writes
    into: files arriving through that URL are ingested as this upload's images, and nothing ever
    closes it, because completion only closes requests recorded on a row.

    Creating the folder is also what makes concurrent creates safe. Two requests proposing the same
    name both reach this point; Dropbox gives it to exactly one of them, and the other moves on to
    the next candidate, so they can never race to insert the same unique name.

    Any conflict -- a folder, a file, a file in the way of the path -- means the name is taken and
    another one will do. Every other ApiError is a real failure and raises.
    """
    try:
        dbx.files_create_folder(folder_path)
        return True
    except dropbox.exceptions.ApiError as exc:
        error = exc.error
        path_is_occupied = hasattr(error, "is_path") and error.is_path() and error.get_path().is_conflict()
        if not path_is_occupied:
            raise

        return False


def clone_data_sheet(file, sheet_name, dropbox_folder_name, dbx=None):
    """
    Uploads a copy of the data sheet to the upload folder in dropbox

    Arguments
    ---
        - file (InMemoryUploadedFile): The temporary file object created from submitting the upload form.
        - upload (images.models.Upload): The upload obj that was created to pull info from.
        - dbx: Dropbox client instance (optional, will be created if not provided)
    """
    if dbx is None:
        dbx = create_dropbox_client()

    if dbx is None:
        raise ValueError("Dropbox credentials not configured")

    file_bytes = file.read()

    path = f"/{dropbox_folder_name}/data_sheet/{sheet_name}"

    response = dbx.files_upload(file_bytes, path, mode=dropbox.files.WriteMode.overwrite)


def check_image_valid(image):
    image_file_path = f"{settings.MEDIA_URL}{image.thumbnail_gcloud_path}"

    if not urlparse(image_file_path).scheme:
        # Locally MEDIA_URL is a relative path ("/media/") that requests cannot fetch; read the
        # thumbnail from media storage instead. In the cloud it is the public bucket URL.
        return _check_stored_thumbnail_valid(image)

    response = requests.get(image_file_path)

    if response.status_code == 200:
        # Get the image data
        try:
            PILImage.open(BytesIO(response.content)).convert("RGB")
            return True
        except OSError:  # UnidentifiedImageError, or a truncated image that fails to load
            logging.info(f"Couldn't open image {image_file_path}. Staged for deletion.")
            return False
    else:
        logging.info(f"Couldn't retrieve image {image_file_path} - {response.status_code} {response.reason}.")
        return None


def _check_stored_thumbnail_valid(image):
    try:
        with default_storage.open(image.thumbnail_gcloud_path) as thumbnail:
            PILImage.open(thumbnail).convert("RGB")
        return True
    except FileNotFoundError:
        logging.info(f"Couldn't retrieve image {image.thumbnail_gcloud_path} from media storage.")
        return None
    except OSError:  # UnidentifiedImageError, or a truncated image that fails to load
        logging.info(f"Couldn't open image {image.thumbnail_gcloud_path}. Staged for deletion.")
        return False


def precompute_context_images(upload):
    # Precompute context images for each img in the upload
    CONTEXT_AMOUNT = 20

    upload_images = Image.objects.filter(upload=upload)

    for image in upload_images:
        if image.trigger_timestamp is not None:
            image.context_image_gcloud_paths = list(
                Image.objects.filter(
                    upload=image.upload,
                    upload__camera_station=image.upload.camera_station,
                    trigger_timestamp__lt=image.trigger_timestamp,
                    trigger_timestamp__gt=image.trigger_timestamp - timedelta(minutes=10),
                )
                .exclude(thumbnail_gcloud_path__isnull=True)
                .exclude(thumbnail_gcloud_path="")
                .values_list("thumbnail_gcloud_path", flat=True)[:CONTEXT_AMOUNT]
            ) + list(
                Image.objects.filter(
                    upload=image.upload,
                    upload__camera_station=image.upload.camera_station,
                    trigger_timestamp__gte=image.trigger_timestamp,
                    trigger_timestamp__lt=image.trigger_timestamp + timedelta(minutes=10),
                )
                .exclude(thumbnail_gcloud_path__isnull=True)
                .exclude(thumbnail_gcloud_path="")
                .values_list("thumbnail_gcloud_path", flat=True)[:CONTEXT_AMOUNT]
            )
            image.save()


def get_dropbox_file_listing(dropbox_folder_path: str, dbx=None) -> list:
    """Function to get a list of files in a dropbox directory."""
    if dbx is None:
        dbx = create_dropbox_client()

    if dbx is None:
        raise ValueError("Dropbox credentials not configured")

    logging.info("Retrieving file listing for the dropbox directory..")
    # NOTE: retry on error is already built into the dropbox client and is not required here
    # Next, get the list of all files in this directory and create relevant image objects
    response = dbx.files_list_folder(dropbox_folder_path, recursive=True)
    # Recursively gather all the entries
    entries = response.entries
    # TODO: The part where pagination happens is untested
    while response.has_more:
        response = dbx.files_list_folder_continue(response.cursor)
        entries += response.entries

    logging.info(f"Directory listing successful. A total of {len(entries)} entries were retrieved.")

    return entries


def preretrieve_file_metadata(entries, metadata_dict, dbx=None):
    if dbx is None:
        dbx = create_dropbox_client()

    if dbx is None:
        raise ValueError("Dropbox credentials not configured")

    preretrieved_metadata_lock = threading.Lock()

    def append_metadata(entry):
        # Uses dbx from closure
        data = dbx.files_get_metadata(entry.path_lower, include_media_info=True)

        with preretrieved_metadata_lock:
            metadata_dict[entry.path_lower] = data

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_THREADS_FOR_DROPBOX_API) as executor:
        futures = [
            executor.submit(
                append_metadata,
                entry=entry,
            )
            for entry in entries
        ]


def get_metadata_with_retry(preretrieved_metadata, entry, max_retries=10, delay=10):
    retries = 0
    while retries < max_retries:
        try:
            response = preretrieved_metadata[entry.path_lower]
            return response
        except KeyError:
            retries += 1
            time.sleep(delay)
    return None


# Right after files land, Dropbox may still be extracting a photo's media info and reports it as
# pending. Ask again a few times before leaving the file for a later Resume.
MEDIA_INFO_PENDING_RETRIES = 3
MEDIA_INFO_PENDING_DELAY = 10


def get_ready_metadata(response, dbx):
    """The file's metadata once Dropbox has its media info, or None if it is still pending."""
    for _ in range(MEDIA_INFO_PENDING_RETRIES):
        if not response.media_info.is_pending():
            return response
        time.sleep(MEDIA_INFO_PENDING_DELAY)
        response = dbx.files_get_metadata(response.path_lower, include_media_info=True)
    return None if response.media_info.is_pending() else response


# Dropbox won't make a thumbnail of a photo it can't read: one that is broken, too large, or in a
# format it doesn't thumbnail. Failing the file would keep its upload unprocessed for good, so the
# photo is left unprocessed instead and the upload finishes. Its image row is kept, so it still
# counts against the upload's processed total and can be found and reprocessed later.
# A conversion error may be passing, so it is tried again after each of these delays first.
CONVERSION_ERROR_RETRY_DELAYS = (5, 15)


def unreadable_image_error(exc):
    """Dropbox's thumbnail error if it refused because of the file itself, otherwise None."""
    if not isinstance(exc, dropbox.exceptions.ApiError) or not isinstance(exc.error, dropbox.files.ThumbnailV2Error):
        return None
    error = exc.error
    if error.is_unsupported_image() or error.is_unsupported_extension() or error.is_conversion_error():
        return error
    return None


def process_image_unless_unreadable(img_obj):
    """process_image's result, or None if Dropbox can't make a thumbnail of the photo."""
    delays = list(CONVERSION_ERROR_RETRY_DELAYS)
    while True:
        try:
            return process_image(img_obj)
        except dropbox.exceptions.ApiError as exc:
            error = unreadable_image_error(exc)
            if error is None:
                raise
            if not error.is_conversion_error() or not delays:
                logging.warning(
                    f"Dropbox can't make a thumbnail of {img_obj.dropbox_file_path_display} ({error}). "
                    f"Leaving it unprocessed."
                )
                return None
            time.sleep(delays.pop(0))


def process_dropbox_file(upload: Upload, entry: dropbox.files.FileMetadata, preretrieved_metadata: dict, dbx=None):
    """Process each file in the dropbox directory."""
    # By default, processed return True. This is to ensure that non-image files don't affect upload status
    processed = True

    # Process only files
    if isinstance(entry, dropbox.files.FileMetadata):
        # Retrieve their metadata along with media info
        response = get_metadata_with_retry(preretrieved_metadata, entry)
        if response is None:
            logging.error(f"No metadata retrieved for {entry.path_display}. Leaving it for a later run.")
            return False

        # Dropbox gives media info only for photos and videos. Anything else, such as the data
        # sheet saved into the folder, needs no processing.
        if response.media_info is None:
            return processed

        if response.media_info.is_pending():
            response = get_ready_metadata(response, dbx or create_dropbox_client())
            if response is None:
                logging.warning(f"Media info still pending for {entry.path_display}. Leaving it for a later run.")
                return False

        # Get media info
        media_info = response.media_info.get_metadata()

        # Next, only process image or video content
        if isinstance(media_info, (dropbox.files.PhotoMetadata, dropbox.files.VideoMetadata)):
            try:
                img_obj, created = Image.objects.get_or_create(
                    upload=upload,
                    dropbox_file_name=response.name,
                    dropbox_file_path=response.path_lower,
                    dropbox_file_path_display=response.path_display,
                    dropbox_content_hash=response.content_hash,
                    dropbox_file_id=response.id,
                    file_size=response.size,
                    is_video=isinstance(media_info, dropbox.files.VideoMetadata),
                )
            except IntegrityError:
                # unique_active_dropbox_hash: the same photo is already imported, from this upload or
                # another (a card that wasn't wiped, or a copy in a second folder). Skip the copy.
                original = Image.objects.filter(dropbox_content_hash=response.content_hash, deleted=False).first()
                if original is None:
                    raise
                logging.warning(
                    f"{response.path_display} is a copy of {original.dropbox_file_path_display} "
                    f"(upload {original.upload_id}), which is already imported. Skipping it."
                )
                return True

            if created:
                # Update other fields along with custom data extracted if they exist
                if media_info.time_taken:
                    img_obj.trigger_timestamp = media_info.time_taken
                if media_info.dimensions:
                    img_obj.height = media_info.dimensions.height
                    img_obj.width = media_info.dimensions.width
                if media_info.location:
                    img_obj.latitude = media_info.location.latitude
                    img_obj.longitude = media_info.location.longitude
                if img_obj.is_video and media_info.duration:
                    img_obj.duration = media_info.duration

                img_obj.save()

            # Once all the image objects are created, process them
            # This involves getting an image thumbnail and saving it to google cloud storage
            # followed by running ML to detect and identify objects in the image
            if not img_obj.processed and not img_obj.is_video:
                # NOTE: Without waiting for a return value, the thread will continue to run and skip the coroutine object
                # Also, processed state is updated only after the image has been processed
                processed = process_image_unless_unreadable(img_obj)
                if processed is None:
                    # No thumbnail can be made: keep the row, unprocessed, and let the upload finish.
                    return True

                # Remove corrupted images
                img_valid = check_image_valid(img_obj)
                if img_valid is False:
                    logging.info(f"Corrupted image found in file {response.name}. Removing from database.")
                    img_obj.delete()
                    return True

    # Processed is set to False if the file is a valid image & the processing failed
    return processed


# Function to process an upload
# This is triggered inside a separate thread to asynchronously process the upload
# The processing includes getting a directory listing using dropbox API and creating
# & processing image objects retrieved.


def process_upload(upload_id: uuid.UUID, dbx=None):
    """Function to process a dropbox upload.
    This function creates image objects corresponding to the files in the dropbox directory
    """
    if dbx is None:
        dbx = create_dropbox_client()

    if dbx is None:
        raise ValueError("Dropbox credentials not configured")

    # This thread can start before the model save is completed on update
    # To ensure the latest copy of the object is retrieved here, the function
    # will wait until the "upload_complete" flag is set in the retrieved object
    # TODO: This is a hacky piece of code. Might need a cleaner implementation here
    num_retries = 5
    seconds_between_attempts = 2
    logging.info(f"Thread initiated. Waiting for upload '{upload_id}' to be committed to database..")
    for _ in range(num_retries):
        # Get the upload object
        upload = Upload.objects.get(pk=upload_id)
        # Break out of the loop if upload_complete flag is set
        if upload.upload_complete:
            break
        # Else wait for the specified number of seconds
        else:
            time.sleep(seconds_between_attempts)

    logging.info(
        f"Starting processing of upload '{upload.id}' from camera station '{upload.camera_station}' retreived on {upload.date_retrieved}"
    )

    # Skip processing if the upload is already processed
    if upload.processed:
        logging.info(f"Upload '{upload.id}' already processed. Skipping processing..")
        return

    if upload.upload_method == "E":
        logging.info("Closing dropbox request..")
        # If not, first close the dropbox request & update the object status
        dbx.file_requests_update(id=upload.dropbox_request_id, open=False)
        upload.dropbox_request_open = False

    # Save the upload object
    upload.save()
    logging.info("Successfully closed dropbox request.")

    # Get the list of file entries in the dropbox directory
    entries = get_dropbox_file_listing(upload.dropbox_folder_path, dbx)

    # Save the item count in a global dict
    dropbox_item_counts[f"{upload_id}"] = len(entries)

    # Process each dropbox entry inside a thread. Throttle the number of threads as needed
    # NOTE: This is a thread safe operation since image objects are independent functions over a dropbox entry & the upload
    # Even in case of multiple threads processing the same upload, at the very worst, it'll result in re-processing the
    # same image object. Bounding box detection will be done again but won't be stored as long as there is no variation
    # in the output of MegaDetector (which is likely)

    # This multithreaded operation is run inside a thread pool instead of manual thread creation
    processed_status = []

    # Skip checking already-processed entries
    processed_list = upload.images.filter(processed=True).values_list("dropbox_file_path", flat=True)
    logging.info(f"{len(entries)} entries found. Skipping processed entries...")

    entries = [entry for entry in entries if entry.path_lower not in processed_list]
    logging.info(f"Processing remaining {len(entries)} entries.")

    # Pre-retrieve metadata for all files asynchronously
    preretrieved_metadata = {}

    metadata_thread = threading.Thread(target=preretrieve_file_metadata, args=(entries, preretrieved_metadata, dbx))
    metadata_thread.start()

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_THREADS_FOR_IMAGE_PROCESSING) as executor:
        # Process each entry in the dropbox directory
        futures = [
            executor.submit(
                process_dropbox_file,
                upload=upload,
                entry=entry,
                preretrieved_metadata=preretrieved_metadata,
                dbx=dbx,
            )
            for entry in entries
        ]

        for i, processed in enumerate(concurrent.futures.as_completed(futures)):
            try:
                processed = processed.result()
                processed_status.append(processed)

                if i % 200 == 0:
                    logging.info(f"Processed {i+1}/{len(entries)} entries.")
            except Exception as e:
                # A file that raised was not processed: keep the upload unprocessed so Resume retries it.
                logging.exception(f"Error processing entry {i+1}/{len(entries)} - {e}")
                processed_status.append(False)

    # Only if all files are successfully processed, mark the upload as processed
    if all(processed_status):
        precompute_context_images(upload)
        # NOTE: Processed is set to True for non-image files by default since they don't require any processing
        logging.info("All images processed. Marking upload as processed..")
        # Mark the upload as processed.
        upload.processed = True
        # Save the upload object
        upload.save()
        logging.info("Upload saved successfully.")
    else:
        logging.error("Processing failed for one or more images. Upload not marked as processed.")

    # Remove the item count from dict when processing complete
    dropbox_item_counts.pop(upload_id, None)


# For uploads still processing,
# save total item count to accurately show progress in upload list.
dropbox_item_counts = {}


def get_dropbox_item_count(upload_id: str):
    return dropbox_item_counts.get(upload_id, "?")
