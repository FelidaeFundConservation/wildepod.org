# Voting Logic

How votes decide whether an annotation is accepted. [ANNOTATION_PIPELINE.md](ANNOTATION_PIPELINE.md) covers where
the votes come from and what happens to the image afterwards.

```mermaid
flowchart TD
    A["Votes on a category,<br/>species or activity"] --> B["Add up the score<br/>Volunteer or bot: 1<br/>Staff or expert: 5"]
    B --> C{"Score?"}
    C -->|"2 or more"| D["VALID"]
    C -->|"-1 to 1"| E["UNCERTAIN"]
    C -->|"-2 or less"| F["INVALID"]
    D --> G["The box takes its result<br/>from its tags"]
    E --> G
    F --> G
```

## The rule

```
score = creator's weight + weights of everyone who accepted - weights of everyone who rejected
```

Creating an annotation counts as a vote for it.

| Who | Weight |
| --- | ---: |
| Volunteer, or a detection model | 1 |
| Staff or expert | 5 |
| The bot that approves single-person images | 5 |

| Score | Validity | Meaning |
| --- | --- | --- |
| 2 or more | `VALID` | Accepted |
| -1 to 1 | `UNCERTAIN` | Needs more votes |
| -2 or less | `INVALID` | Rejected |

### Examples

| Votes | Score | Result |
| --- | ---: | --- |
| A model creates it | 1 | `UNCERTAIN` |
| A model creates it, 1 volunteer accepts | 2 | `VALID` |
| A model creates it, 1 volunteer rejects | 0 | `UNCERTAIN` |
| A model creates it, 3 volunteers reject | -2 | `INVALID` |
| Staff create it | 5 | `VALID` |
| A model creates it, staff reject | -4 | `INVALID` |
| A model creates it, 2 volunteers accept, staff reject | -2 | `INVALID` |
| A model creates it, 3 volunteers accept, staff reject | -1 | `UNCERTAIN` |
| A model creates it, 1 staff member accepts, another rejects | 1 | `UNCERTAIN` |

As the last two show, a staff vote usually settles the result, but not always.

## Boxes

A box's `validity` comes from its categories, species and activities, not from the votes on the box itself:

| The box's tags | The box |
| --- | --- |
| At least one is `VALID` | `VALID` |
| None is `VALID`, and at least one is `UNCERTAIN` or not worked out yet | `UNCERTAIN` |
| All are `INVALID` | `INVALID` |
| It has none | `NULL`, meaning unseen |

This is why rejecting a box also rejects its tags (`reject_children()`). Without that, a tag nobody voted on
would stay `UNCERTAIN` and keep the whole image from finishing.

## When it is worked out

`validity` is stored in the database, so pages can filter on it without adding up votes. `vote()` doesn't change
it. It is recalculated once at the end of each save, by the `calculate...AnnotationFlags()` functions.

```python
Category.objects.valid()
Species.objects.uncertain()
image.boundingbox_set.valid_or_uncertain()
```

`compute_validity()` also has a mode where a staff or expert vote decides the result outright. The site doesn't
use it: only tests call it that way.

## Changing the rule

- Change `compute_validity()` and `_weight()`, then update
  [test_compute_validity.py](siteapps/images/tests/test_compute_validity.py).
- [export_images.sql](siteapps/exports/export_images.sql) has its own copy of the weights and thresholds. Change
  both together. It gives the approval bot a weight of 1.
- Stored results don't update by themselves. `manage.py report_validity_flips` counts how many of each result
  the rule would give, without writing anything. `manage.py backfill_validity` recalculates every stored
  `validity`, but not the images' stage flags.

## Where to look

| What | Where |
| --- | --- |
| `compute_validity()`, `_weight()`, `vote()` and `reject_children()` | [processors/annotation.py](siteapps/images/processors/annotation.py) |
| Storing the results, and working out boxes from tags | [views/annotation.py](siteapps/images/views/annotation.py) |
| The `validity` fields and `.valid()` filters | [models/annotation.py](siteapps/images/models/annotation.py) |
| Recalculating stored results | [backfill_validity.py](siteapps/images/management/commands/backfill_validity.py), [report_validity_flips.py](siteapps/images/management/commands/report_validity_flips.py) |
