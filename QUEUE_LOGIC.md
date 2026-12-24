# Queue Logic

How the site decides which image to show an annotator next. The step before is
[UPLOAD_PIPELINE.md](UPLOAD_PIPELINE.md), and the step after is
[ANNOTATION_PIPELINE.md](ANNOTATION_PIPELINE.md).

This is the path for ordinary annotation, from **Classify > Category & Species**:

```mermaid
flowchart TD
    A["Annotator opens<br/>the annotation page"] --> B{"Already has a batch<br/>with images left?"}
    B -->|Yes| G["Show the next image"]
    B -->|No| C{"Is a prebuilt<br/>batch free?"}
    C -->|Yes| D["Assign it to them"] --> G
    C -->|No| E["Search the database for up to<br/>100 images and cache the list"]
    E --> F{"Found any?"}
    F -->|Yes| G
    F -->|No| H["Nothing left to annotate"]
    G --> I["Annotator saves or skips"]
    I --> B
```

## Which images are in the pool

For species work, an image is offered to a volunteer when all of these are true:

- it has been processed, and its upload isn't deleted;
- it has a box above the detector's confidence threshold;
- a box is still `UNCERTAIN`, or its category is settled but its species isn't. Images with only people or
  vehicles don't need a species;
- this person hasn't already saved or skipped it;
- it isn't reported or flagged for species review, and staff haven't reviewed it.

Images from high-priority uploads come first, then likely cats. The rules are in `species_pipeline_query()`,
`activity_pipeline_query()` and `Image.volunteer_pool_filters()`.

## The kinds of queue

| Queue | Who can open it | Where the images come from |
| --- | --- | --- |
| Category & Species | everyone | a prebuilt batch, or else a new search |
| Animal Activity, Human Behavior | only staff get the menu links | the same |
| Custom Annotations | everyone | a new search, by date, site and camera |
| Staff Review Needed | staff and experts | a new search for flagged images |
| Reported Images | staff and experts | a new search for reported images |
| Assigned to me, or a queue made from search results | staff and experts | a list that a person picked |

## Where a queue is stored

**In the database, as an `ImageQueue`.** There are two kinds, told apart by `image_order`:

- **Prebuilt batches** have an empty `image_order`. There are up to 100, of about 100 images each. They are
  shared: a batch goes to whoever needs one next, and can be handed to someone else after an hour without
  changes.
- **Picked lists** have their order saved in `image_order`, and `position` records how far the person has got.
  Staff make them from the search page, for themselves or for an expert. They skip the pool rules above,
  because someone chose those images on purpose.

**In Datastore, as a list of image ids.** Everything marked "a new search" above uses this. The list belongs to
one person and expires after an hour. Locally, an in-memory stand-in replaces Datastore.

## Leaving the pool

- **Skipped by three people.** `auto_flag_for_staff()` flags the image for staff review, but only in the
  pipeline where it was skipped. An image nobody could identify can still be offered for activity work.
- **Reported.** The image moves to Reported Images, even if it is also flagged.
- **Saved by staff or an expert, or its flag cleared by staff.** This sets `staff_reviewed_at`, and the image
  doesn't go back to volunteers.

## Things to know

- **Loading the home page rebuilds the batches** when there are none, or when any queue is over 12 hours old.
  `PrecomputeImageQueuesView` does this. It deletes the existing queues first, including picked lists and
  work assigned to experts.
- **Batches are built for species work only,** but the activity pages take from them too.
- **A new search prefers images that the species model recognized.** The others are only served when no
  recognized ones are left.

## Where to look

| What | Where |
| --- | --- |
| Choosing the next image | `populate_view_context()` and `get_precomputed_queue()` in [views/annotation.py](siteapps/images/views/annotation.py) |
| Pool rules | `species_pipeline_query()` and `activity_pipeline_query()` in the same file |
| New searches | `gather_queue_images()` in the same file |
| Prebuilt batches, picked lists and assigning to experts | [views/image.py](siteapps/images/views/image.py) |
| `ImageQueue`, and the staff review fields | [models/image.py](siteapps/images/models/image.py) |
| Tests | [test_pipeline_queue_routing.py](siteapps/images/tests/test_pipeline_queue_routing.py), [test_searched_queue_order.py](siteapps/images/tests/test_searched_queue_order.py), [test_staff_review_flag.py](siteapps/images/tests/test_staff_review_flag.py) |
