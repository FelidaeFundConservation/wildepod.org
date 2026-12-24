# Upload Pipeline

How a camera card's images become `Image` rows that are ready to annotate. The next step is
[QUEUE_LOGIC.md](QUEUE_LOGIC.md).

```mermaid
flowchart TD
    A["Volunteer creates an upload<br/>for a camera station"] --> B["The site makes<br/>a Dropbox folder"]
    B --> C["Volunteer adds images<br/>and marks the upload complete"]
    C --> D["A background thread<br/>lists the files"]
    D --> E["For each photo: save a thumbnail,<br/>then run the detection models"]
    E --> I["Each image can be queued<br/>as soon as it is done"]
    E --> F{"Every file<br/>handled?"}
    F -->|Yes| G["Upload is processed"]
    F -->|No| H["Someone presses<br/>Resume Processing"]
    H --> D
```

## The steps

1. **Create.** `UploadCreateView` saves an `Upload` and calls `setup_dropbox_paths()`, which creates a folder
   named after the retrieval date, macro site and station. If that name is taken, it adds a number. The
   volunteer either gets a Dropbox file request link or uploads from the shared WildePod Dropbox account.
2. **Complete.** Ticking the box on the Finalize page sets `upload_complete`, and `UploadCompleteView` starts
   `process_upload()` in a background thread.
3. **List.** `process_upload()` closes the file request, lists the folder and skips the images it has already
   processed. It handles the rest ten at a time.
4. **Import each file.** `process_dropbox_file()` creates an `Image` with the capture time, size and position
   that Dropbox read from the file. `process_image()` then does the rest:
   - saves a thumbnail to media storage;
   - runs MegaDetector, which adds a `BoundingBox` and a `Category` (animal, person or vehicle) for each
     detection;
   - runs the species model, whose results are kept in `species_ai_detections` as suggestions for annotators,
     not as votes;
   - completes the image straight away if its only box is a person at high confidence. See
     [ANNOTATION_PIPELINE.md](ANNOTATION_PIPELINE.md#special-cases).

   The image can then be queued for annotation, even while the rest of the upload is still importing.
5. **Finish.** If every file was handled, the upload is marked `processed`, and each image gets a list of the
   images taken within ten minutes of it, for annotators to compare.

## What an upload's status means

| On the upload list | `upload_complete` | `processed` |
| --- | --- | --- |
| Pending | no | no |
| Processing | yes | no |
| Complete | yes | yes |

An upload that failed partway stays under Processing, and looks the same as one that is still running.

## What happens to each file

| File | Result |
| --- | --- |
| Photo | Imported and run through the models |
| Video | Gets an `Image` row, but no thumbnail or detections |
| Anything else, such as the data sheet | Ignored |
| Copy of a photo that is already imported, from any upload | Skipped. Copies are matched by content hash |
| Photo that Dropbox can't make a thumbnail of | Row kept but left unprocessed. The upload can still finish |
| Photo whose saved thumbnail won't open | Row deleted. The upload can still finish |
| Photo that failed for another reason, such as a model error | Left unprocessed. The upload doesn't finish, so Resume retries it |

## Things to know

- **The import runs inside the web server.** If the server restarts, or App Engine stops the instance, the
  import stops too. **Resume Processing**, under the
  upload list's Processing tab, picks up where it left off. It restarts one upload at a time.
- **Time corrections aren't applied during the import.** Entering one on the upload form only records it.
  Someone has to apply it afterwards from the upload's time correction page.
- **Deleting an upload hides it.** Its images stay in the database, marked `deleted`, and it can be recovered.

## Running it locally

The same code runs, with two parts swapped by `config.settings.local`:

| Setting | Local value | Effect |
| --- | --- | --- |
| `UPLOAD_SOURCE` | `local_folder` | `LocalFolderClient` reads folders under `local_uploads/` instead of Dropbox |
| `DETECTOR_BACKEND` | `fake` | `fake_detector.py` makes up repeatable detections |

See [Trying an upload](README.md#trying-an-upload) in the README.

## Where to look

| What | Where |
| --- | --- |
| Creating, completing and resuming | [views/upload.py](siteapps/images/views/upload.py) |
| The import | [processors/upload.py](siteapps/images/processors/upload.py) |
| Thumbnails and models | [processors/image.py](siteapps/images/processors/image.py) |
| Models | [models/upload.py](siteapps/images/models/upload.py), [models/image.py](siteapps/images/models/image.py) |
| Dropbox and the local stand-in | [dropbox_client.py](siteapps/images/utils/dropbox_client.py), [local_folder_client.py](siteapps/images/utils/local_folder_client.py) |
| Tests | [test_processors_upload.py](siteapps/images/tests/test_processors_upload.py), [test_upload_pipeline_failures.py](siteapps/images/tests/test_upload_pipeline_failures.py) |
