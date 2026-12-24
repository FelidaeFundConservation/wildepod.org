# Annotation Pipeline

What happens when an annotator saves an image: how their changes become votes, and how the site decides that
the image is finished. The step before is [QUEUE_LOGIC.md](QUEUE_LOGIC.md). The voting rule itself is in
[VOTING_LOGIC.md](VOTING_LOGIC.md).

```mermaid
flowchart TD
    A["Annotator saves an image"] --> B["Compare the boxes they sent<br/>with the boxes they were shown"]
    B --> C["Box removed:<br/>reject it"]
    B --> D["Box added:<br/>create it"]
    B --> E["Box kept:<br/>vote on its tags"]
    C --> F["Recalculate which<br/>annotations are valid"]
    D --> F
    E --> F
    F --> G{"Enough agreement?"}
    G -->|Yes| H["Mark the category, species<br/>or activity stage complete"]
    G -->|No| I["Offer the image<br/>to another annotator"]
```

## What gets stored

Every annotation hangs off a box on an image:

```
Image
 └── BoundingBox
      ├── Category   animal, person, vehicle or unknown
      ├── Species    a SpeciesName, such as Bobcat
      └── Activity   an ActivityType
```

All four annotation models record who created the row (`created_by`), who agreed (`accepted_by`), who disagreed
(`rejected_by`) and the result (`validity`). An `Annotator` is either a person or a bot, so MegaDetector's boxes
are voted on like anyone else's.

## From a save to votes

Both annotation pages post to `annotation_processor()`, which calls `process_annotations()` and then
`handle_changes()`. That works through the boxes in this order:

| The annotator | What happens |
| --- | --- |
| Removed a box that a person drew, and is its creator, staff or an expert | The box is deleted |
| Removed any other box, including any that a model made | They reject the box and all its tags |
| Added a box | The box and its tag are created. For a species, the category is worked out from it |
| Moved a box slightly (under 2% of the image), or is its creator, staff or an expert | The box is moved |
| Moved someone else's box further than that | They reject the old box and its tags, and a new box is created |
| Chose a tag on a box they kept | They accept that tag, or create it, and reject the box's other tags of that kind |

Choosing a species also votes on the category: Bobcat accepts `animal` and rejects the others.

All votes go through `vote()`, which only records who accepted and who rejected. If someone rejects their own
annotation, it is deleted, unless others had accepted it. Then it passes to one of them.

## From votes to a finished image

After the votes, three functions run on the image, in this order: `calculateCategoryAnnotationFlags()`,
`calculateSpeciesAnnotationFlags()` and `calculateActivityAnnotationFlags()`. Each one:

1. works out the `validity` of each tag from its votes;
2. works out the `validity` of each box from its tags;
3. decides whether its stage is complete.

| Stage | Complete when |
| --- | --- |
| Category | No category or box is `UNCERTAIN`, and at least one box isn't `INVALID` |
| Species | Category is complete, no species is `UNCERTAIN` and at least one is `VALID`, and two people have checked it or staff or an expert has backed one |
| Activity | The image has wild animals or people, no activity is `UNCERTAIN` and at least one is `VALID`, and two people have checked it or staff or an expert has backed one |

The image must also have been processed. A stage can go back to incomplete if later votes disagree. These
functions also set `has_humans`, `has_wild_animals` and similar flags, which the queues and searches use.

## Special cases

- **Skipping** casts no votes. It records who skipped, and the third skip sends the image to staff. See
  [QUEUE_LOGIC.md](QUEUE_LOGIC.md#leaving-the-pool).
- **Batch tagging** applies one tag to every box in the other images of a burst (`tag_batch()`). It only works
  if the image being saved has a single tag. The votes are recorded for every image, but only the main image is
  recalculated, so the others keep their old `validity` and stage flags until something recalculates them.
- **A single person.** If the models find exactly one box, and it is a person with a confidence of at least
  `SINGLE_HUMAN_AUTO_APPROVE_CONFIDENCE`, `auto_approve_single_human()` approves it during the upload. A bot
  with the same voting weight as staff casts the vote, so no annotator has to see the image.

If you write code that calls `vote()` outside this flow, run the three `calculate...` functions and save the
image afterwards. Otherwise the stored results won't match the votes.

## Where to look

| What | Where |
| --- | --- |
| Handling a save, and the three `calculate...` functions | [views/annotation.py](siteapps/images/views/annotation.py) |
| Turning changes into votes, batch tagging and auto-approval | [processors/annotation.py](siteapps/images/processors/annotation.py) |
| The annotation models | [models/annotation.py](siteapps/images/models/annotation.py) |
| Tests | [test_processors_annotation.py](siteapps/images/tests/test_processors_annotation.py), [test_views_annotation.py](siteapps/images/tests/test_views_annotation.py) |
