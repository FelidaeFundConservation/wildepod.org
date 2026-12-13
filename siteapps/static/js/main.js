/*
 * Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */

let hoveredAnnotation = null;

// Case and accent insensitive, so "steller" finds "Steller's Jay" and "senor" would find "Señor".
// Curly apostrophes count as straight ones: names like "Merriam’s Chipmunk" use the curly one,
// and nobody types it.
function normalizeForSearch(text) {
    return text
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .replace(/[\u2018\u2019]/g, "'")
        .toLowerCase();
}

// Every species in one tab that matches the query, best matches first. A species matches when
// each word of the query appears somewhere in its name, so "grey squ" finds "Eastern grey squirrel".
// Names that start with the query come first, then names with a word that starts with it, then the
// rest; the sort is stable, so ties keep the order the buttons are in.
function searchSpecies(tab, query) {
    const normalizedQuery = normalizeForSearch(query).trim();
    const tokens = normalizedQuery.split(/\s+/).filter(Boolean);
    if (tokens.length === 0) {
        return [];
    }

    const matches = [];
    for (const group of Object.values(tab["data"])) {
        for (const item of group["items"]) {
            const name = normalizeForSearch(item.name);
            if (!tokens.every(token => name.includes(token))) {
                continue;
            }

            let rank = 2;
            if (name.startsWith(normalizedQuery)) {
                rank = 0;
            } else if (name.split(/[^a-z0-9]+/).some(word => word.startsWith(tokens[0]))) {
                rank = 1;
            }
            matches.push({ item, rank });
        }
    }

    matches.sort((a, b) => a.rank - b.rank);
    return matches.map(match => match.item);
}

// Widget for category selection
// Modified example from here - https://recogito.github.io/guides/editor-widgets/
// This is a second order function that takes a list of categories and returns a category selection widget
function createCategoryWidget(widgetData, pipeline) {
    widgetData = JSON.parse(widgetData)

    // Annotorious builds the widget afresh whenever the annotation changes, tagging it included, so
    // a click on a search match would come back as an empty search and the grouped list, with the
    // new tag somewhere in a group, possibly a closed one: as if the click did nothing. The query is
    // kept here, outside the widget, by a click on a match, and the next widget built takes it back.
    let queryToRestore = null;

    return function (args) {
        // 1. Find the current class in the annotation, if any
        let currentClassBody = args.annotation ?
            args.annotation.bodies.find(function (b) {
                return b.purpose == 'classifying';
            }) : null;

        // 2. Keep the value in a variable
        let currentClassValue = currentClassBody ? currentClassBody.value : null;
        let currentClassConfidence = currentClassBody ? currentClassBody.confidence : null;
        let currentUpdateStatus = currentClassBody ? currentClassBody.updated : false;

        // 3. Triggers callbacks on user action
        let addTag = function (evt) {
            if (currentClassBody) {
                args.onUpdateBody(currentClassBody, {
                    type: 'TextualBody',
                    purpose: 'classifying',
                    value: evt.target.dataset.tag,
                    confidence: 1.0,
                    updated: true
                });
            } else {
                args.onAppendBody({
                    type: 'TextualBody',
                    purpose: 'classifying',
                    value: evt.target.dataset.tag,
                    confidence: 1.0,
                    updated: true
                });
            }
        }

        // 4. This part renders the UI elements
        // Render the classes as clickable buttons
        let createButton = function (data, multiColumn) {
            let selected = data.name == currentClassValue ? "btn-primary" : "btn-light";
            let colClass = multiColumn ? 'col-3' : 'col-12'

            let badge = typeof recentTags !== 'undefined' && recentTags.includes(data.name) ? `
                <span style="position:absolute; font-size: 8px;"
                      class="badge rounded-pill bg-dark"
                >
                    <text style="font-size: 8px">Recent Tag</text>
                </span>` : "";

            badge = (badge == "" && data.has_vote) ? `
                <span style="position:absolute; font-size: 8px;"
                      class="badge rounded-pill bg-secondary"
                >
                      <text style="font-size: 8px">Has Vote In Image</text>
                </span>` : badge;

            let color = "";

            if (data.ai_detection) {
                badge = `
                <span style="position:absolute; font-size: 8px; pointer-events: none; background-color: #3d8ed1"
                      class="badge rounded-pill"
                >
                      <text class="text-white" style="font-size: 8px">Computer Vision Suggestion</text>
                </span>`;
                color = `style="border: 2px solid #3d8ed1;"`
            }

            let buttonHtml = `
                <div class="${colClass} p-0 m-0 d-flex position-relative">
                    <button class="btn ${selected} align-items-center m-1 btn-tag" data-tag="${data.name}" ${color}>
                        ${data.name}
                    </button>
                    ${badge}
                </div>`;

            return buttonHtml;
        }

        // Render the entire widget
        let displayTextHtml = "";

        if (currentClassValue) {
            if (currentUpdateStatus) {
                displayTextHtml = `<em>Classified as <b> <mark>${currentClassValue}</mark> </b></em>`;
            }
            else {
                displayTextHtml = `<em>Classified as: <b> <mark>${currentClassValue}</mark> </b><br/>Confidence: <b>${currentClassConfidence}</b></em>`;
            }
        }
        else {
            displayTextHtml = "<em>Select the type of object and click save</em>";
        }

        const row = "row"

        let container = document.createElement("div");

        // Search lives in the Animal tab, where the long list is; Person and Vehicle hold a handful
        // of buttons each. It searches animals only, as its place says, across every group, so
        // nobody has to guess which group a species is in. While it holds a query the groups give
        // way to one grid of matches. It stays pinned at the top while the list scrolls.
        const searchTab = "animal";
        const searchHtml = `
            <div class="species-search-bar position-sticky top-0 bg-white text-start px-2 pb-2"
                 style="z-index: 3;">
                <div class="input-group">
                    <span class="input-group-text bg-white"><i class="bi bi-search"></i></span>
                    <input type="search"
                           class="form-control species-search"
                           placeholder="Search animals"
                           aria-label="Search animals"
                           autocomplete="off"
                           spellcheck="false">
                </div>
                <div class="species-search-hint small text-muted mt-1"
                     style="min-height: 1.5em;"
                     aria-hidden="true"></div>
                <div class="species-search-announcer visually-hidden" aria-live="polite"></div>
            </div>
            <div class="species-search-results m-2 p-2 row d-none"></div>`;

        // Show species for person, animal, and vehicle in separate tabs
        categoryTabsHtml = pipeline == "species" ? `
            <nav>
                <div class="nav nav-tabs p-3" id="nav-tab" role="tablist">
                    ${Object.entries(widgetData).map((keyValueTuple) => {
                        const key = keyValueTuple[0]
                        const value = keyValueTuple[1]

                        const tabSelected = (
                            !currentClassValue && value["open"])
                            || Object.values(value["data"]).some(
                                subgroup => subgroup["items"].some(
                                    item => item.name === currentClassValue
                                )
                        ) ? "show active" : "";
                        return `
                        <a class="nav-link d-none d-sm-inline ${tabSelected}"
                            id="nav-${key}-tab"
                            data-bs-toggle="tab"
                            href="#nav-${key}"
                            role="tab"
                            aria-controls="nav-${key}"
                            aria-selected="false">
                            <text class="small">
                                ${key.charAt(0).toUpperCase() + key.slice(1).toLowerCase()}
                            </text>
                        </a>`;
                    }).join('')}
                </div>
            </nav>
            <nav id="nav-menu">
                <div class="tab-content p-3">
                  ${Object.entries(widgetData).map(keyValueTuple => {
                    const key = keyValueTuple[0]
                    const value = keyValueTuple[1]
                    const tabSelected = (
                            !currentClassValue && value["open"])
                            || Object.values(value["data"]).some(
                                subgroup => subgroup["items"].some(
                                    item => item.name === currentClassValue
                                )
                        ) ? "show active" : "";
                    return `
                    <div class="tab-pane fade p-0 text-center ${tabSelected}"
                        id="nav-${key}"
                        role="tabpanel"
                        aria-labelledby="nav-${key}-tab"
                        style="max-height: 75vh; overflow-y: auto;">
                        ${key === searchTab ? searchHtml : ""}
                        <div class="${key === searchTab ? "species-browse" : ""}">
                        ${
                            Object.entries(widgetData[key]["data"]).map(([key, values]) => {
                                const hexKey = "C" + [...key]
                                    .map(char => char.charCodeAt(0).toString(16).padStart(2, '0'))
                                    .join('');
                                return key != "null" ? `
                                <div class="accordion" id="${hexKey}-accordion">
                                    <div class="accordion-item">
                                        <h2 class="accordion-header" id="${hexKey}-header">
                                        <button class="accordion-button collapsed"
                                                type="button"
                                                data-bs-toggle="collapse"
                                                data-bs-target="#${hexKey}-collapse"
                                                aria-expanded="false"
                                                aria-controls="${hexKey}-collapse"
                                        >
                                            ${key}
                                        </button>
                                        </h2>
                                        <div id="${hexKey}-collapse"
                                            class="accordion-collapse collapse ${(values["open"] || values["items"].some(value => value['name'] === currentClassValue)) && "show"}"
                                            aria-labelledby="${hexKey}-collapse"
                                            data-bs-parent="#${hexKey}-accordion"
                                        >
                                        <div id="${hexKey}-list" class="accordion-body m-2 p-2 row">
                                            ${values["items"].map((value) => {
                                                return createButton(value, values["items"].length > 3)
                                            }).join('')}
                                        </div>
                                        </div>
                                    </div>
                                </div>
                                ` : `
                                <div id="${hexKey}-list" class="m-2 p-2 row">
                                ${values["items"].map((value) => {
                                        return createButton(value, values["items"].length > 3)
                                    }).join('')}
                                </div>
                                `
                            }).join('')
                        }
                        </div>
                    </div>
                    `
                  }).join('')}
                </div>
            </nav>` : "";

        container.innerHTML = `${categoryTabsHtml}`;

        const searchInput = container.querySelector(".species-search");
        if (searchInput) {
            const browse = container.querySelector(".species-browse");
            const results = container.querySelector(".species-search-results");
            const hint = container.querySelector(".species-search-hint");
            const announcer = container.querySelector(".species-search-announcer");
            const pane = searchInput.closest(".tab-pane");
            let currentMatches = [];
            // Set once anything is typed (or a query is put back) in this picker; see the keydown.
            let typedIn = false;

            // Taken once: only the widget built right after the click gets it.
            const restoredQuery = queryToRestore;
            queryToRestore = null;

            // The other tabs by their labels, for the no-match hint: " Not an animal? Try the
            // Person or Vehicle tab."
            const otherTabs = Object.keys(widgetData)
                .filter(key => key !== searchTab)
                .map(key => key.charAt(0).toUpperCase() + key.slice(1).toLowerCase());
            const otherTabsHint = otherTabs.length > 0
                ? ` Not an animal? Try the ${otherTabs.join(" or ")} tab.`
                : "";

            // Where the box's current tag is among the matches, Enter saves it rather than tagging
            // anything, so typing a name and pressing Enter twice tags and saves. That holds for a
            // match picked by mouse too: after clicking the second match, Enter must not switch the
            // tag back to the first.
            const taggedMatchIndex = () => currentMatches.findIndex(item => item.name === currentClassValue);

            // The hint is shown at once but spoken only once typing pauses. Spoken live, a screen
            // reader's echo of each letter cut it off, and when the last letter left the text as it
            // was ("fo" and "fox" both give Gray fox first) nothing changed to be read at all. Emptied
            // on every keystroke and filled after the pause, it is read every time, once. That also
            // reads "Tagged as …" after a match is picked, which arrives in a newly built picker.
            let announceTimer;
            const setHint = function (text) {
                hint.textContent = text;
                announcer.textContent = "";
                clearTimeout(announceTimer);
                announceTimer = setTimeout(() => { announcer.textContent = text; }, 500);
            };

            const showResults = function () {
                const query = searchInput.value;
                currentMatches = searchSpecies(widgetData[searchTab], query);
                const searching = query.trim() !== "";
                typedIn = typedIn || query !== "";

                // Annotorious places the editor by its height: a tall one is pinned to the top of
                // the window, a short one sits just above the box. Without this, every keystroke that
                // changed the number of matches resized the editor and threw the whole thing, the
                // search field included, a couple of hundred pixels up or down. Holding the tab at
                // the height it had when the search began keeps the editor still; the matches fill
                // that space and the empty part stays empty.
                if (searching && !pane.style.minHeight) {
                    pane.style.minHeight = `${pane.offsetHeight}px`;
                } else if (!searching) {
                    pane.style.minHeight = "";
                }

                browse.classList.toggle("d-none", searching);
                results.classList.toggle("d-none", !searching);

                if (!searching) {
                    results.innerHTML = "";
                    setHint("");
                    return;
                }

                results.innerHTML = currentMatches.map(item => createButton(item, true)).join("");

                // Ring what Enter acts on, the tagged match or else the first: a wrong tag ends up in
                // the data, and the choice should be visible before the key is pressed. A ring rather
                // than a border, since Computer Vision suggestions already have a border of their own.
                const tagged = taggedMatchIndex();
                const ringed = results.querySelectorAll(".btn-tag")[tagged >= 0 ? tagged : 0];
                if (ringed) {
                    ringed.style.boxShadow = "0 0 0 3px rgba(var(--bs-primary-rgb), 0.6)";
                }

                if (currentMatches.length === 0) {
                    // Someone typing "car" or "hiker" is in the wrong tab, not misspelling.
                    setHint(`No animals match “${query.trim()}”.${otherTabsHint}`);
                } else if (tagged >= 0) {
                    setHint(`Tagged as ${currentClassValue}. Press Enter to save.`);
                } else if (currentMatches.length === 1) {
                    setHint(`Press Enter to tag as ${currentMatches[0].name}.`);
                } else {
                    setHint(
                        `Press Enter to tag as ${currentMatches[0].name} · ${currentMatches.length} matches`);
                }
            };

            searchInput.addEventListener("input", showResults);

            // The page binds bare keys on the whole document (keybindings.js): Backspace and Delete
            // delete the box, Space hides every box, the arrows change image and Enter clicks Ok.
            // None of that may fire while someone is typing a name, so keys stay in the box. But the
            // box takes focus whenever the editor opens, so while it is empty those keys go on to the
            // page as they did before it existed. Backspace and Delete only until something is typed:
            // after that, one press too many (or holding the key) to clear a word would delete the
            // box. Shift+Enter still submits the image, and Enter on an empty box still clicks Ok.
            // Enter with a query clicks the ringed match's button, the same as a mouse click; when
            // the box's tag is already among the matches it clicks Ok instead, and with no match it
            // does nothing.
            const passWhenEmpty = new Set(["Backspace", "Delete", "Space", "ArrowLeft", "ArrowRight"]);
            // Keys whose keydown went on to the page, so their keyup does too. The keyup is decided
            // by the keydown, not by the box as it is then: forward-deleting the last letter leaves
            // the box empty by keyup, and that Delete must not reach Annotorious and delete the box.
            const passedKeys = new Set();

            searchInput.addEventListener("keydown", function (event) {
                if (event.key === "Enter" && event.shiftKey) {
                    return;
                }
                const deletes = event.code === "Backspace" || event.code === "Delete";
                if (searchInput.value === "" && passWhenEmpty.has(event.code) && !(deletes && typedIn)
                        && !event.ctrlKey && !event.metaKey && !event.altKey) {
                    passedKeys.add(event.code);
                    return;
                }
                if (event.key === "Escape") {
                    // A search field clears itself on Escape keydown, which would leave nothing to
                    // check on keyup and let Annotorious close the editor. Clear it on keyup instead.
                    if (searchInput.value !== "") {
                        event.preventDefault();
                    }
                    return;
                }
                if (event.key === "Enter") {
                    if (searchInput.value.trim() === "" || taggedMatchIndex() >= 0) {
                        return;
                    }
                    event.preventDefault();
                    const button = results.querySelector(".btn-tag");
                    if (button) {
                        button.click();
                    }
                }
                event.stopPropagation();
            });

            // Annotorious has its own shortcuts on keyup: Escape closes the editor and Delete deletes
            // the selected box, so forward-deleting a letter would throw the box away. Keyups stay
            // in the box too, except Escape on an empty box, which closes the editor as before, and
            // keys whose keydown went on to the page. With a query, Escape clears it first.
            searchInput.addEventListener("keyup", function (event) {
                if (passedKeys.delete(event.code)) {
                    return;
                }
                if (event.key === "Escape") {
                    if (searchInput.value === "") {
                        return;
                    }
                    searchInput.value = "";
                    showResults();
                }
                event.stopPropagation();
            });

            // Runs before the container's click listener tags the box and Annotorious rebuilds the
            // widget. Enter's click on the ringed match comes through here too.
            results.addEventListener("click", function (event) {
                if (event.target.classList.contains("btn-tag")) {
                    queryToRestore = searchInput.value;
                }
            });

            // Put the query back once the widget is on the page: the tab's height, which holds the
            // editor still while searching, can only be measured then. Not tied to a fine pointer
            // like the focus below, since a tap on a match needs it as much as a click.
            if (restoredQuery) {
                setTimeout(() => {
                    searchInput.value = restoredQuery;
                    showResults();
                }, 0);
            }

            // Ready to type whenever the Animal tab is showing: when a box opens on it, and when
            // someone switches to it. Only with a mouse or trackpad: on a touch screen focusing would
            // throw up the keyboard over the image. A box that opens on Person or Vehicle leaves
            // focus alone, since the field is hidden there.
            if (window.matchMedia("(pointer: fine)").matches) {
                const focusSearch = () => searchInput.focus({ preventScroll: true });
                setTimeout(() => {
                    if (searchInput.offsetParent !== null) {
                        focusSearch();
                    }
                }, 0);
                container.querySelector(`#nav-${searchTab}-tab`).addEventListener("shown.bs.tab", focusSearch);
            }
        }


        container.addEventListener('click', function (event) {
            if (event.target.classList.contains('btn-tag')) {
                addTag(event);
            }
        });

        $(`.tooltip`).remove();

        return container;
    }
}


/* Create a wrapper to render annotations & the widget for a given image element
 Annotations a list of objects created that look like this
  {
    "id": "701ade3e-6efd-4e2d-9b4f-6471f1a075ee",
    "class": "animal",
    "x": 0.00035992,
    "y": 0.41679,
    "w": 0.024461,
    "h": 0.063281,
  }
*/
function renderBoundingBoxes(imageElementID, annotations, widgets, config) {
    // Initialize a megadetector annotation widget
    let anno = Annotorious.init({
        image: imageElementID,
        widgets: widgets,
        fragmentUnit: 'percent',
        ...config
    });
    // Load each passed annotation
    for (const annotation of annotations) {
        anno.addAnnotation(
            {
                "@context": "http://www.w3.org/ns/anno.jsonld",
                "id": annotation.id,
                "type": "Annotation",
                "body": [{
                    "type": "TextualBody",
                    "purpose": "classifying",
                    "category": annotation.categoryType,
                    "value": annotation.category,
                    "confidence": annotation.confidence
                }],
                "target": {
                    "selector": {
                        "type": "FragmentSelector",
                        "conformsTo": "http://www.w3.org/TR/media-frags/",
                        "value": `xywh=percent:${annotation.x * 100},${annotation.y * 100},${annotation.w * 100},${annotation.h * 100}`,
                    }
                }
            }
        );
    }
    // Return the annotation object to be used by the caller
    return anno
}


// Function to consume an annoatation object, a container element and
// create a list of preview images from the original image
const uniqueColors = ["red", "orange", "lightgreen", "lightsteelblue", "cyan", "mediumpurple", "pink"]
function appendToast(cleanedId, type, messageHtml) {
    $(`.toast.hide`).remove();

    $(".toast-container").append(`
        <small>
            <div id="toast-${type}-${cleanedId}"
                    class="toast align-items-center fade"
                    role="alert" aria-live="assertive"
                    aria-atomic="true"
            >
                <div class="d-flex">
                    <div class="toast-body">
                        ${messageHtml}
                    </div>
                </div>
            </div>
        </small>`)

    $(document).ready(function () {
        $(`#toast-${type}-${cleanedId}`).toast('show');
    });
}

function checkNoAnnotations() {
    let annotationPreviewContainer = $(`#annotations-preview`);
    let bboxesPreviewContainer = $(`#bboxes-preview`);

    if ($("[class^='preview-']").length == 0) {
        annotationPreviewContainer.html(`<h6 class="display-6 small"><i class="bi bi-bounding-box-circles"></i>&nbsp;&nbsp;<i>(No annotations found on image.)</i></text><br>`);
        bboxesPreviewContainer.html(`<h5 class="display-5"><i class="bi bi-bounding-box-circles"></i>&nbsp;&nbsp;<i>(No annotations found on image.)</i></text><br>`);
    }
}

function updateAnnotationCount() {
    $(`#annotations-card-header`).text(`Annotations (${anno.getAnnotations().length})`)
}

function renderBoundingBoxPreviews(imageElementID, anno) {
    let imageElement = document.getElementById(imageElementID);

    let annotationPreviewContainer = $(`#annotations-preview`);
    let bboxesPreviewContainer = $(`#bboxes-preview`);

    bboxesPreviewContainer.empty();
    annotationPreviewContainer.empty()

    let boxNum = 1;

    $('[data-toggle="tooltip"]').tooltip('dispose');
    $(`.tooltip`).remove();

    displayOverlappingPairs(anno, imageElement);

    const sortAnnotations = anno.getAnnotations()
    sortAnnotations.sort((a, b) => b.body[0].confidence - a.body[0].confidence);

    for (const annotation of sortAnnotations) {
        if (annotation.type !== "Annotation") continue;

        let annotationText = annotation.body[0].value && annotation.body[0].value != 'unannotated' ? annotation.body[0].value : "(No Annotation)";
        let highlight = annotationText == "(No Annotation)" ? `style="background-color: #FFCCCB"` : "";

        // A tag the image arrived with, rather than one set in this session -- the widget sets
        // `updated` whenever a person picks a species. Staff opening a flagged image from a
        // search are shown its existing tags already filled in, which reads as work they have
        // just done unless it says otherwise.
        const existingTagBadge = (annotationText !== "(No Annotation)" && !annotation.body[0].updated)
            ? `<span class="badge rounded-pill bg-light text-muted border ms-1" style="font-size: 9px">existing</span>`
            : "";

        // Remove the pound sign to work with Jquery
        const cleanedId = annotation.id.replace("#", "");
        const boxColor = uniqueColors[(boxNum - 1) % uniqueColors.length];

        let categoryIcon = "";
        let category = annotation.body[0].category;

        if (category == "person") {
            categoryIcon = `<i class="bi bi-person-fill"></i>`;
        }
        else if (category == "vehicle") {
            categoryIcon = `<i class="bi bi-car-front-fill"></i>`;
        }
        else if (category == "animal") {
            categoryIcon = `<i class="fa-solid fa-paw"></i>`;
        }

        const confidence = annotation.body[0].confidence && annotation.body[0].confidence !== 1 ? ` | <em>conf: ${annotation.body[0].confidence}</em></text>` : ``;

        // Setup the basic card
        let annotationHtml = `<div class="preview-${cleanedId} preview-lite card p-0 mb-3" style="outline-width: 8px; outline-style: groove; outline-color: ${boxColor}">
            <div class="card-body m-0 fw-bold">
                <button class="hide-${cleanedId} border-0 bg-transparent"><i class="bi bi-eye"></i></button>
                <button class="delete-${cleanedId} border-0 bg-transparent"><i class="bi bi-trash text-danger"></i></button>
                <span ${highlight} class="annotation-label-${cleanedId} small">&nbsp;&nbsp;${categoryIcon}&nbsp;&nbsp;${annotationText}${confidence}&nbsp;&nbsp;&nbsp;</span>${existingTagBadge}
            </div>
        </div>`

        annotationPreviewContainer.append(annotationHtml);

        // Setup the bbox preview card
        let bboxHtml = `<div class="preview-${cleanedId} card p-0 m-2" style="width: 250px; outline-width: 8px; outline-style: groove; outline-color: ${boxColor}">
        <div class="card-header py-2">
            <text class="annotation-label-${cleanedId} my-0 py-0" ${highlight}><i class="bi bi-eye"></i>&nbsp;&nbsp;<b>${annotationText}</b>${confidence}
            </div>
            <div id="bbox-preview-body-${cleanedId}" class="card-body">
            </div>
            <div class="card-footer text-muted border-bottom">Box ${boxNum}</div>
            <div class="btn-group" role="group">
                <button class="hide-${cleanedId} btn btn-outline-secondary w-50 m-0 border-0 bg-light">Hide Box</button>
                <button class="delete-${cleanedId} btn btn-outline-danger w-50 m-0 border-0 bg-light">Delete Box</button>
            </div>
        </div>`

        $(`#bboxes-preview`).append(bboxHtml);

        const preview = $(`.preview-${cleanedId}`);
        const rectAnnotation = $(`[data-id='${annotation.id}']`);

        let innerRect = rectAnnotation.find(".a9s-inner");
        innerRect.addClass(`${boxColor}`);
        // Show tooltips on submit button hover
        innerRect.attr("data-toggle", "tooltip")
            .attr("title", annotationText)
            .addClass("preSubmitTooltip");

        $(`#save_annotations`).hover(
            function () {
                $('.preSubmitTooltip').tooltip('show');
            },
            function () {
                $('.preSubmitTooltip').tooltip('hide');
            }
        )

        timeout = null;

        // Highlighting the preview on hover
        setRectHighlight(annotation.id, preview, backgroundColor = true);

        innerRect.hover(
            function () {
                preview.css("background-color", "rgba(255, 255, 0, 0.5)")
                hoveredAnnotation = annotation;
            },
            function () {
                preview.css("background-color", "rgba(255, 255, 0, 0.0)")
                $(this).css("background-color", "transparent")

                hoveredAnnotation = null;
            }
        )

        innerRect.mousedown(function (event) {
            switch (event.which) {
                // Right click hides the bbox
                case 3:
                    hide();
                    appendToast(cleanedId, "hide", `<kbd><i class="bi bi-eye-slash"></i>&nbsp;(<i class="bi bi-mouse"> RIGHTCLICK</i>)</kbd>&nbsp;&nbsp;Hid box '${annotationText}.'</i>`)
                    break;

            }
        })


        // Handle visual changes for hiding bboxes
        const hide = function (speed = 300) {
            $(`.tooltip`).remove();
            const eyeIcon = preview.find(".bi");

            if (!preview.hasClass("bbox-hidden")) {
                eyeIcon.removeClass("bi-eye").addClass("bi-eye-slash");
                innerRect.removeClass("preSubmitTooltip");
                rectAnnotation.hide(speed = speed);
                preview.addClass("bbox-hidden");
                preview.addClass("opacity-50");
            }
            else {
                eyeIcon.removeClass("bi-eye-slash").addClass("bi-eye");
                innerRect.addClass("preSubmitTooltip");
                rectAnnotation.show(speed = speed);
                preview.removeClass("bbox-hidden");
                preview.removeClass("opacity-50");
            }

            hiddenBoxes = $(`.bbox-hidden:not(.preview-lite)`);
        };

        hideButton = $(`.hide-${cleanedId}`);
        hideButton.click(hide);

        hideButton.on('persistHide', function () {
            hide(0);
        });

        $(`.delete-${cleanedId}`).click(function () {
            userHasDeletedBox = true;
            showBboxWarningMsg();

            anno.removeAnnotation(annotation.id);
            preview.remove();
            updateAnnotationCount();

            checkNoAnnotations();
        });

        let canvas = createMaintainedAspectRatioCanvas(annotation, cleanedId, imageElement);
        $(`#bbox-preview-body-${cleanedId}`).append(canvas);

        // Open the annotation widget when the label is clicked
        previewLabel = $(`.annotation-label-${cleanedId}`);
        previewLabel.click(function () {
            anno.selectAnnotation(annotation.id);
        })

        previewLabel.attr("data-toggle", "tooltip")
            .attr("title", "Click To Annotate");

        // Show the previews in the staff annotation overview modal as well.
        let canvasClone = createMaintainedAspectRatioCanvas(annotation, `-clone-${cleanedId}`, imageElement);
        $(`#staff-modal-card-${annotation.id}`).empty();
        $(`#staff-modal-card-${annotation.id}`).append(canvasClone);


        boxNum++;

        showBboxWarningMsg();
    }

    checkNoAnnotations();
    updateAnnotationCount();

    // Hide the previously hidden boxes after each re-render
    reHideBboxes();
    adjustImage();
    $(function () {
        $('[data-toggle="tooltip"]').tooltip();
    })
}

function setRectHighlight(annotationId, element, backgroundColor = false) {
    const rectAnnotation = $(`[data-id='${annotationId}']`);
    let innerRect = rectAnnotation.find(".a9s-inner");

    function hover() {
        if (backgroundColor) {
            $(this).css("background-color", "rgba(255, 255, 0, 0.5)");
        }
        innerRect.css("fill", "rgba(255, 255, 0, 0.2)")
    }

    function unhover() {
        if (backgroundColor) {
            $(this).css("background-color", "rgba(255, 255, 255, 1.0)");
        }
        innerRect.css("fill", "transparent")
    }


    $(element).hover(hover, unhover);
}

function reHideBboxes(fade = false) {
    for (box of hiddenBoxes) {
        let id = $(box).attr("class").split(" ")[0].replace("preview-", "");

        if (fade) {
            $(`.hide-${id}`).first().trigger("click");
        } else {
            $(`.hide-${id}`).first().trigger("persistHide");
        }
    }
}

function createMaintainedAspectRatioCanvas(annotation, cleanedId, imageElement) {
    // Box was deleted
    if (!imageElement) return

    // Get the bounding box for the annotation
    let x, y, w, h;
    [x, y, w, h] = annotation.target.selector.value.split(':')[1].split(',').map(function (x) { return parseFloat(x).toFixed(5) });
    [x, y, w, h] = [x * 0.01 * imageElement.naturalWidth, y * 0.01 * imageElement.naturalHeight, w * 0.01 * imageElement.naturalWidth, h * 0.01 * imageElement.naturalHeight].map(Math.round)

    // Next, create a canvas element & add to the column
    let canvas = document.createElement('canvas');
    let context = canvas.getContext("2d");
    canvas.id = 'canvas-' + cleanedId;
    canvas.width = 250;
    canvas.style.maxWidth = '100%';
    canvas.height = canvas.width;

    // Calculate height of destination canvas to maintain aspect ratio
    let dx, dy, dw, dh;
    if (w > h) {
        dx = 0;
        dw = canvas.width;
        dh = Math.round(h * (dw / w));
        dy = canvas.height / 2 - dh / 2;
    } else {
        dy = 0;
        dh = canvas.width;
        dw = Math.round(w * (dh / h));
        dx = Math.round((canvas.width - dw) / 2);
    }
    context.drawImage(imageElement, x, y, w, h, dx, dy, dw, dh);

    canvas.style.backdropFilter = "brightness(0%)";

    return canvas;
}

// Detect bounding boxes pair with a high percentage overlap.
// User can confirm if pairings are unique or duplicates
const overlapThreshold = 0.55;
function getOverlappingBboxes(anno) {
    let annotations = anno.getAnnotations();
    const uniqueOverlappingPairings = new Set();


    for (let firstIndex = 0; firstIndex < annotations.length; firstIndex++) {
        for (let secondIndex = firstIndex + 1; secondIndex < annotations.length; secondIndex++) {
            var [bbox1X1, bbox1Y1, bbox1W, bbox1H] = annotations[firstIndex].target.selector.value.split(":")[1].split(",");
            var [bbox2X1, bbox2Y1, bbox2W, bbox2H] = annotations[secondIndex].target.selector.value.split(":")[1].split(",");

            // Get the ending x and y coord of each bbox
            let bbox1X2 = parseFloat(bbox1X1) + parseFloat(bbox1W);
            let bbox1Y2 = parseFloat(bbox1Y1) + parseFloat(bbox1H);
            let bbox2X2 = parseFloat(bbox2X1) + parseFloat(bbox2W);
            let bbox2Y2 = parseFloat(bbox2Y1) + parseFloat(bbox2H);

            // Calculate points of overlapping area
            let overlapX1 = Math.max(bbox1X1, bbox2X1);
            let overlapY1 = Math.max(bbox1Y1, bbox2Y1);
            let overlapX2 = Math.min(bbox1X2, bbox2X2);
            let overlapY2 = Math.min(bbox1Y2, bbox2Y2);

            // Calculate area of bboxes
            let overlapWidth = overlapX2 - overlapX1;
            let overlapHeight = overlapY2 - overlapY1;

            if (overlapWidth > 0 && overlapHeight > 0) {
                overlapArea = overlapWidth * overlapHeight;

                let bbox1Area = parseFloat(bbox1W) * parseFloat(bbox1H);
                let bbox2Area = parseFloat(bbox2W) * parseFloat(bbox2H);

                let bbox1OverlapPercentage = overlapArea / bbox1Area;
                let bbox2OverlapPercentage = overlapArea / bbox2Area;

                let maxOverlap = Math.max(bbox1OverlapPercentage, bbox2OverlapPercentage);

                if (maxOverlap >= overlapThreshold) {
                    uniqueOverlappingPairings.add([[annotations[firstIndex], annotations[secondIndex]], maxOverlap]);
                }
            }
        }
    }
    return uniqueOverlappingPairings;
}


// Show overlapping bboxes for user to check if they're the same subject
function displayOverlappingPairs(anno, imageElement) {
    const uniqueOverlappingPairings = getOverlappingBboxes(anno);
    const container = $(`#deduplicate-bboxes`);
    container.empty();

    let count = 1;

    const noDuplicatesTextHtml = `<h6 class="small"><i class="bi bi-check"></i>&nbsp;&nbsp;No overlapping boxes with similarity >${Math.round(overlapThreshold * 100)}% found.</h6>`;

    if (uniqueOverlappingPairings.size > 0) {
        for (pairing of uniqueOverlappingPairings) {
            let overlapPercentage = Math.round(pairing[1] * 100);

            let cleanedId1 = pairing[0][0].id.replace("#", "");
            let cleanedId2 = pairing[0][1].id.replace("#", "");

            const canvas1 = createMaintainedAspectRatioCanvas(pairing[0][0], `duplicate-check-${cleanedId1}-${count}`, imageElement);
            const canvas2 = createMaintainedAspectRatioCanvas(pairing[0][1], `duplicate-check-${cleanedId2}-${count}`, imageElement);

            const duplicateEntryHtml = `<div id="duplicate-compare-${count}" data-first=${cleanedId1} data-second=${cleanedId2} class="card w-100 mt-0 p-0 mb-3">
                <div class="card-header">${overlapPercentage}% Overlap</div>
                <div class="card-body">
                    <div id="duplicate-canvases-${count}" class="row"></div>
                </div>
                <div class="card-footer py-2">
                    <div id="duplicate-delete-${count}" class="row"></div>
                </div>
            </div>`

            container.append(duplicateEntryHtml);

            let entryCanvasSection = $(`#duplicate-canvases-${count}`);
            entryCanvasSection.append(canvas1);
            entryCanvasSection.append(canvas2);

            $(canvas1).addClass("w-50");
            $(canvas2).addClass("w-50");

            let entryDeleteSection = $(`#duplicate-delete-${count}`);

            let deleteButton1 = `<div class="col-6"><button class="btn btn-outline-danger w-50 remove-duplicate" data-target="${pairing[0][0].id}">Delete Box</button></div>`
            let deleteButton2 = `<div class="col-6"><button class="btn btn-outline-danger w-50 remove-duplicate" data-target="${pairing[0][1].id}">Delete Box</button></div>`

            entryDeleteSection.append(deleteButton1);
            entryDeleteSection.append(deleteButton2);

            setRectHighlight(pairing[0][0].id, canvas1, backgroundColor = false);
            setRectHighlight(pairing[0][1].id, canvas2, backgroundColor = false);

            count++;
        }

        // Set the delete event handlers
        function clearElements() {
            updateAnnotationCount();

            if (container.children().length == 0) {
                container.append(noDuplicatesTextHtml);
            }
            renderBoundingBoxPreviews(imageElement.id, anno);
        }

        $(`.remove-duplicate`).each(function () {
            setRectHighlight($(this).attr("data-target"), $(this), backgroundColor = false);
        })
        $(`.remove-duplicate`).click(function () {
            anno.removeAnnotation($(this).attr("data-target"));
            clearElements();
        });
    }
    else {
        container.append(noDuplicatesTextHtml);
    }
}
