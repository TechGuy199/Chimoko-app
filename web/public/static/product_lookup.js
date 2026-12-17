// The product list: typing a product's name shows the closest products already entered (from a datalist). Picking one, or typing
// its name exactly, fills in its item code, and the page's own script then fills in everything else it knows about that product
// (category, unit, seeds or items per pack, grams per pack). So a product such as Musketeer is entered once and reused.
(function () {
    document.querySelectorAll("input[data-product-lookup]").forEach(function (input) {
        const target = document.getElementById(input.dataset.productLookup);
        const list = document.getElementById(input.getAttribute("list"));
        const hint = input.dataset.lookupHint ? document.getElementById(input.dataset.lookupHint) : null;
        if (!target || !list) return;
        function match() {
            const typed = input.value.trim().toLowerCase();
            if (!typed) { if (hint) hint.textContent = ""; return; }
            const option = Array.from(list.options).find(function (o) { return o.value.trim().toLowerCase() === typed; });
            if (!option) { if (hint) hint.textContent = ""; return; }
            if (target.value.trim() !== option.dataset.code) {
                target.value = option.dataset.code;
                target.dispatchEvent(new Event("input", { bubbles: true }));
                target.dispatchEvent(new Event("change", { bubbles: true }));
            }
            if (input !== target && input.value !== option.value) input.value = option.value;
            if (hint) hint.textContent = "Already in the product list as code " + option.dataset.code + ": its details are filled in.";
        }
        input.addEventListener("input", match);
        input.addEventListener("change", match);
    });
})();
