// Log a purchase. A box says whether it is also an inventory item (unticked: an expense, logged in Procurements only).
// The category and department are picked as tiles. For an inventory item, after that:
//  - a seed category asks how many seeds are in one pack (stock is then counted in packs, and the unit is "pack");
//  - an item code that is already in stock shows its own category, department and unit, and the purchase adds to it.
(function () {
    const form = document.getElementById("purchase-form");
    if (!form) return;

    const code = document.getElementById("purchase-code");
    const name = document.getElementById("purchase-name");
    const row = document.getElementById("seeds-row");
    const seeds = document.getElementById("purchase-seeds");
    const note = document.getElementById("seeds-note");
    const unit = document.getElementById("purchase-unit");
    const unitNote = document.getElementById("unit-note");
    const quantityUnit = document.getElementById("quantity-unit");
    const restock = document.getElementById("restock-note");
    const box = document.getElementById("purchase-inventory");
    const codeHint = document.getElementById("code-hint");
    const submit = document.getElementById("purchase-submit");
    const inventoryOnly = Array.from(form.querySelectorAll("[data-inventory-only]"));
    const categories = Array.from(form.querySelectorAll('input[name="category"]'));
    const departments = Array.from(form.querySelectorAll('input[name="department"]'));
    // What it is for: farm use (inventory only), for sale (straight on the POS), or both, split by quantity
    const purposeBox = document.getElementById("purpose-box");
    const purposes = Array.from(form.querySelectorAll('input[name="purpose"]'));
    const quantity = document.getElementById("purchase-quantity");
    const saleRow = document.getElementById("sale-qty-row");
    const saleQty = document.getElementById("purchase-sale-qty");
    const purposeNote = document.getElementById("purpose-note");
    const price = document.getElementById("purchase-price");
    const priceLabel = document.getElementById("price-label");
    const canList = purposeBox && purposeBox.dataset.canList === "1";
    // What one pack holds: seeds in a tin, kg in a bag, litres in a bottle
    const seedsLabel = document.getElementById("seeds-label");
    const contentsRow = document.getElementById("contents-row");
    const contentsLabel = document.getElementById("contents-label");
    const contentsNote = document.getElementById("contents-note");
    const packSize = document.getElementById("purchase-pack-size");
    const packMeasure = document.getElementById("purchase-pack-measure");
    const contentsTotal = document.getElementById("contents-total");
    const contentsHelp = contentsNote ? contentsNote.textContent : "";
    let contentsForced = false;   // true while the contents boxes show an existing item's own pack size
    let purposeTouched = false;   // the choice was made by hand, so a recognised item no longer sets it
    let saleTouched = false;      // the number for sale was typed, so the usual share no longer fills it in
    let purposeFor = null;        // the item code the choice was last filled in from

    let known = {};
    try {
        known = JSON.parse(form.dataset.items || "{}");
    } catch (e) { /* the server still checks everything */ }

    // Same rule as the server: the word "seed" or "seeds" in the category name ("Seedlings" does not count)
    const SEED_WORD = /\bseeds?\b/i;
    let unitWasForced = false;   // true while the unit box shows a value this script put there
    const gramsRow = document.getElementById("grams-row");
    const grams = document.getElementById("purchase-grams");
    const gramsNote = document.getElementById("grams-note");
    let gramsForced = false;     // true while the grams box shows a known product's own weight
    // The batch number is filled in by itself (B and the purchase date) until it is typed over
    const batch = document.getElementById("purchase-batch");
    const bought = form.querySelector('input[name="purchase_date"]');
    let batchTouched = false;
    if (batch) batch.addEventListener("input", function () { batchTouched = true; });
    if (batch && bought) bought.addEventListener("change", function () {
        if (!batchTouched && bought.value) batch.value = "B" + bought.value.replace(/-/g, "").slice(2);
    });

    function choose(radios, value) {
        radios.forEach(function (radio) { radio.checked = radio.value === value; });
    }

    function chosen(radios) {
        const picked = radios.find(function (radio) { return radio.checked; });
        return picked ? picked.value : "";
    }

    function lockUnit(value, message) {
        unit.value = value;
        unit.readOnly = true;
        unitNote.textContent = message;
        unitWasForced = true;
    }

    function freeUnit() {
        if (unitWasForced) unit.value = "";
        unit.readOnly = false;
        unitNote.textContent = "";
        unitWasForced = false;
    }

    function refresh() {
        // Unticked, the purchase is only an expense: no stock, unit, selling price or pack size, and the code is optional
        const inventory = box.checked;
        inventoryOnly.forEach(function (label) { label.hidden = !inventory; });
        code.required = inventory;
        codeHint.textContent = inventory ? "" : "(optional)";
        submit.textContent = inventory ? "Log Purchase & Add to Inventory" : "Log Purchase";

        const typedCode = code.value.trim();
        const item = inventory && Object.prototype.hasOwnProperty.call(known, typedCode) ? known[typedCode] : null;

        if (item) {
            // An item already in stock keeps its own category and department
            choose(categories, item.category);
            choose(departments, item.department);
            restock.hidden = false;
            restock.textContent = "This code is already in stock as “" + item.name + "” under " + item.category + " / " +
                item.department + ". The purchase adds to it and keeps that category and department.";
        } else {
            restock.hidden = true;
        }

        const isSeed = inventory && SEED_WORD.test(chosen(categories));
        row.hidden = !isSeed;
        seeds.required = isSeed;

        if (!inventory) {
            freeUnit();
            unit.value = "";
        } else if (item && item.unit) {
            lockUnit(item.unit, "This item is counted in " + item.unit + ".");
        } else {
            freeUnit();
            if (isSeed) unitNote.textContent = "How the seed comes: a tin, a sachet, a pack. Left empty, it is counted in packs.";
        }
        const packName = unit.value.trim() || "pack";
        quantityUnit.textContent = unit.value.trim() || isSeed ? "(" + packName + ")" : "";
        seedsLabel.textContent = "Seeds in one " + packName;

        // Anything that is not seed can say what one pack holds; an item already measured keeps its own pack size
        contentsRow.hidden = !inventory || isSeed;
        packSize.disabled = packMeasure.disabled = !inventory || isSeed;
        contentsLabel.textContent = "One " + packName + " holds";
        if (item && item.size) {
            packSize.value = item.size;
            packMeasure.value = item.measure;
            packSize.readOnly = packMeasure.readOnly = true;
            contentsForced = true;
            contentsNote.textContent = "This item is counted in " + packName + "s of " + Number(item.size).toLocaleString() + " " + item.measure + ". Use a new item code for a different size.";
        } else {
            if (contentsForced) { packSize.value = ""; packMeasure.value = ""; }
            packSize.readOnly = packMeasure.readOnly = false;
            contentsForced = false;
            contentsNote.textContent = contentsHelp;
        }
        packMeasure.required = !packSize.disabled && packSize.value.trim() !== "";
        paintTotal(inventory, isSeed, packName);

        paintPurpose(inventory, item, isSeed);

        // Grams in one pack of seed: remembered with the product, so a known product fills it in; shows the seeds in a gram
        gramsRow.hidden = !isSeed;
        grams.disabled = !isSeed;
        if (item && item.grams) {
            grams.value = item.grams;
            grams.readOnly = true;
            gramsForced = true;
        } else {
            if (gramsForced) grams.value = "";
            grams.readOnly = false;
            gramsForced = false;
        }
        const g = parseFloat(grams.value), perPack = parseFloat(seeds.value || (item && item.seeds) || "");
        gramsNote.textContent = g > 0 && perPack > 0
            ? "About " + Math.round(perPack / g).toLocaleString() + " seeds in a gram."
            : "Saved with the product, so the seeds in a gram are known next time.";

        if (item && item.seeds) {
            // Already counted in packs of this size, so the size is fixed
            seeds.value = item.seeds;
            seeds.readOnly = true;
            note.textContent = "This item is counted in packs of " + Number(item.seeds).toLocaleString() + " seeds. Use a new item code for a different pack size.";
        } else {
            if (seeds.readOnly) seeds.value = "";
            seeds.readOnly = false;
            note.textContent = "Quantity bought below is counted in packs.";
        }
    }

    // Quantity x what one pack holds: "2 bags x 50 kg = 100 kg", "1 tin x 15,000 seeds = 15,000 seeds"
    function paintTotal(inventory, isSeed, packName) {
        const bought = parseInt(quantity.value, 10) || 0;
        const size = isSeed ? parseFloat(seeds.value) : parseFloat(packSize.value);
        const measure = isSeed ? "seeds" : packMeasure.value.trim();
        if (!inventory || !(bought > 0) || !(size > 0) || !measure) {
            contentsTotal.textContent = "";
            return;
        }
        const total = Math.round(bought * size * 10000) / 10000;
        contentsTotal.textContent = bought.toLocaleString() + " " + packName + (bought === 1 ? "" : "s") + " \u00d7 " + size.toLocaleString() + " " + measure +
            " = " + total.toLocaleString() + " " + measure + " in all.";
    }

    function paintPurpose(inventory, item, isSeed) {
        if (!purposeBox) return;
        // A recognised item starts from what it is usually bought for, until the choice is made by hand
        if (item && item.purpose && !purposeTouched && purposeFor !== code.value.trim() && (canList || item.purpose === "farm")) {
            choose(purposes, item.purpose);
            purposeFor = code.value.trim();
        }
        // Seed packs are planted, never sold as they are
        purposes.forEach(function (radio) { if (radio.value !== "farm") radio.disabled = isSeed || !canList; });
        if (isSeed) choose(purposes, "farm");

        const purpose = chosen(purposes) || "farm";
        const bought = parseInt(quantity.value, 10) || 0;
        const split = inventory && purpose === "both";
        saleRow.hidden = !split;
        saleQty.required = split;
        saleQty.max = bought || "";
        if (split && !saleTouched && bought > 0 && item && item.share !== null && item.share !== undefined) {
            saleQty.value = Math.min(bought, Math.max(0, Math.round(bought * item.share)));
        }
        const selling = inventory && (purpose === "sale" || purpose === "both");
        const hasPrice = !!item;   // an item already in stock has a selling price to keep
        price.required = selling && !hasPrice;
        priceLabel.textContent = selling
            ? (hasPrice ? "Selling price on the POS (blank = keep the current price)" : "Selling price on the POS")
            : "Selling price (blank = keep current, or unit cost if new)";

        let words = "";
        const unitWord = unit.value.trim() ? " " + unit.value.trim() : "";
        if (isSeed) {
            words = "Seeds are planted, so they are kept in inventory for the farm. The seedlings are what goes on the POS.";
        } else if (bought > 0 && purpose === "farm") {
            words = "All " + bought.toLocaleString() + unitWord + " are kept in inventory for the farm. Nothing goes on the POS.";
        } else if (bought > 0 && purpose === "sale") {
            words = "All " + bought.toLocaleString() + unitWord + " go on the POS, ready to sell. None is kept for the farm.";
        } else if (bought > 0 && split) {
            const forSale = parseInt(saleQty.value, 10);
            if (isNaN(forSale)) {
                words = "Enter how many of the " + bought.toLocaleString() + " are for sale; the rest is kept for the farm.";
            } else if (forSale < 0 || forSale > bought) {
                words = "The number for sale must be between 0 and the " + bought.toLocaleString() + " bought.";
            } else {
                words = forSale.toLocaleString() + " for sale \u2192 the POS \u00b7 " + (bought - forSale).toLocaleString() + " for farm use \u2192 inventory only." +
                    (!saleTouched && item && item.share !== null && item.share !== undefined ? " Split the same way as the last purchase of this item; change it if this one is different." : "");
            }
        }
        purposeNote.textContent = words;
    }

    purposes.forEach(function (radio) {
        radio.addEventListener("change", function () { purposeTouched = true; refresh(); });
    });
    if (quantity) quantity.addEventListener("input", refresh);
    if (saleQty) saleQty.addEventListener("input", function () { saleTouched = saleQty.value !== ""; refresh(); });

    // Whatever is paid goes to Accounts with how it was paid, so the method shows whenever something is paid. Paid to a named
    // supplier it is also kept on their statement, and then the reference number is needed too. A known supplier fills in their phone.
    const supplier = document.getElementById("purchase-supplier");
    const supplierPhone = document.getElementById("purchase-supplier-phone");
    const payStatus = document.getElementById("purchase-status");
    const payRow = document.getElementById("pay-method-row");
    const payMethod = document.getElementById("purchase-method");
    const optional = document.getElementById("pay-reference-optional");
    function updatePayment() {
        const paying = payStatus.value !== "Unpaid";
        const named = supplier.value.trim() !== "";
        payRow.hidden = !paying;
        payMethod.required = paying;
        payMethod.disabled = !paying;
        payRow.querySelector("[data-reference]").disabled = !paying;
        // payment_method.js reads this to require the reference once a method is picked
        if (named) payMethod.setAttribute("data-require-reference", "");
        else payMethod.removeAttribute("data-require-reference");
        optional.hidden = named;
        payMethod.dispatchEvent(new Event("change"));
    }
    supplier.addEventListener("input", updatePayment);
    payStatus.addEventListener("change", updatePayment);
    supplier.addEventListener("change", function () {
        const typed = supplier.value.trim().toLowerCase();
        const matches = Array.from(document.querySelectorAll("#known-suppliers option")).filter(function (option) {
            return option.value.toLowerCase() === typed;
        });
        if (matches.length === 1 && !supplierPhone.value.trim()) supplierPhone.value = matches[0].dataset.phone || "";
    });
    updatePayment();

    box.addEventListener("change", refresh);
    code.addEventListener("input", refresh);
    categories.concat(departments).forEach(function (radio) { radio.addEventListener("change", refresh); });
    unit.addEventListener("input", refresh);
    [seeds, packSize, packMeasure, grams].forEach(function (field) { field.addEventListener("input", refresh); });
    refresh();

    // A code that matches an item also fills in its name, unless a name has already been typed
    code.addEventListener("change", function () {
        const item = Object.prototype.hasOwnProperty.call(known, code.value.trim()) ? known[code.value.trim()] : null;
        if (box.checked && item && !name.value.trim()) name.value = item.name;
    });
})();
