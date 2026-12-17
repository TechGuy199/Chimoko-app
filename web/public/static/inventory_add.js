// Add to Inventory: say what one pack holds. Seed asks for the seeds in one pack; anything else can say
// how many items or how much one pack holds (100 pieces, 50 kg). An item already in stock shows its own size.
(function () {
    const form = document.getElementById("add-form");
    if (!form) return;
    const code = document.getElementById("add-code");
    const category = document.getElementById("add-category");
    const unit = document.getElementById("add-unit");
    const quantity = document.getElementById("add-quantity");
    const seedsRow = document.getElementById("add-seeds-row");
    const seeds = document.getElementById("add-seeds");
    const seedsLabel = document.getElementById("add-seeds-label");
    const seedsNote = document.getElementById("add-seeds-note");
    const contentsRow = document.getElementById("add-contents-row");
    const contentsLabel = document.getElementById("add-contents-label");
    const contentsNote = document.getElementById("add-contents-note");
    const size = document.getElementById("add-pack-size");
    const measure = document.getElementById("add-pack-measure");
    const total = document.getElementById("add-pack-total");
    const seedsHelp = seedsNote.textContent;
    const contentsHelp = contentsNote.textContent;
    const SEED_WORD = /\bseeds?\b/i;   // same rule as the server: "Seedlings" does not count
    let forced = false;
    const gramsRow = document.getElementById("add-grams-row");
    const grams = document.getElementById("add-grams");
    let gramsForced = false;

    let known = {};
    try { known = JSON.parse(form.dataset.items || "{}"); } catch (e) { /* the server still checks everything */ }

    function refresh() {
        const typed = code.value.trim();
        const item = Object.prototype.hasOwnProperty.call(known, typed) ? known[typed] : null;
        const isSeed = item ? item.seed : SEED_WORD.test(category ? category.value : "");
        const packName = (item && item.unit) || (unit && unit.value.trim()) || "pack";

        seedsRow.hidden = !isSeed;
        if (gramsRow) {
            gramsRow.hidden = !isSeed;
            grams.disabled = !isSeed;
            if (gramsForced) grams.value = "";
            grams.readOnly = gramsForced = false;
            if (item && isSeed && item.grams) { grams.value = item.grams; grams.readOnly = gramsForced = true; }
        }
        seeds.disabled = !isSeed;
        seeds.required = isSeed && !item;   // a new seed item must say it; one in stock may have none yet
        contentsRow.hidden = isSeed;
        size.disabled = measure.disabled = isSeed;
        seedsLabel.textContent = "Seeds in one " + packName;
        contentsLabel.textContent = "Items or amount in one " + packName;

        if (forced) { seeds.value = ""; size.value = ""; measure.value = ""; }
        forced = false;
        seeds.readOnly = size.readOnly = measure.readOnly = false;
        seedsNote.textContent = seedsHelp;
        contentsNote.textContent = contentsHelp;
        if (item && isSeed && item.seeds) {
            seeds.value = item.seeds;
            seeds.readOnly = true;
            forced = true;
            seedsNote.textContent = "This item is counted in packs of " + Number(item.seeds).toLocaleString() + " seeds. Use a new item code for a different pack size.";
        } else if (item && !isSeed && item.size) {
            size.value = item.size;
            measure.value = item.measure;
            size.readOnly = measure.readOnly = true;
            forced = true;
            contentsNote.textContent = "This item is counted in " + packName + "s of " + Number(item.size).toLocaleString() + " " + item.measure + ". Use a new item code for a different size.";
        }
        measure.required = !measure.disabled && size.value.trim() !== "";

        const count = parseInt(quantity.value, 10) || 0;
        const each = isSeed ? parseFloat(seeds.value) : parseFloat(size.value);
        const what = isSeed ? "seeds" : measure.value.trim();
        if (count > 0 && each > 0 && what) {
            const all = Math.round(count * each * 10000) / 10000;
            total.textContent = count.toLocaleString() + " " + packName + (count === 1 ? "" : "s") + " × " + each.toLocaleString() + " " + what +
                " = " + all.toLocaleString() + " " + what + " in all.";
        } else {
            total.textContent = "";
        }
    }

    [code, category, unit, quantity, seeds, size, measure].forEach(function (el) {
        if (!el) return;
        el.addEventListener("input", refresh);
        el.addEventListener("change", refresh);
    });
    refresh();
})();
