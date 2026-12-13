// Launch screen: three seedlings grow out of the soil, then the company's name pops up and holds for a moment before the app
// opens (about three seconds in all). It ends once the page is ready and the name has shown, never after 6 seconds; if the page
// is still loading, the seedlings sway until it is. It shows each time the app is opened (once per tab or window), not on every
// page inside it. Skip (or Esc) ends it at once. Loaded in the page head with the name in data-name, so it covers the page before
// anything is painted. Pure CSS and SVG: nothing extra to download.
(function () {
    const KEY = "ms-splash-shown";
    const script = document.currentScript;
    try {
        if (sessionStorage.getItem(KEY)) return;   // already shown since the app was opened in this tab
        sessionStorage.setItem(KEY, "1");
    } catch (e) {
        return;   // storage blocked: better no launch screen than one on every page
    }

    // The name as people say it: "PLACID SEEDLINGS" typed in capitals shows as "Placid Seedlings"
    let name = ((script && script.dataset.name) || "Placid Seedlings").trim();
    if (name === name.toUpperCase()) name = name.toLowerCase().replace(/\b\w/g, function (c) { return c.toUpperCase(); });

    const root = document.documentElement;
    const calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const SHOWN_MS = calm ? 900 : 2900;   // grown, name popped up and held: the shortest it shows
    const MAX_MS = 6000;                  // the longest, however slow the page
    root.classList.add("splash-on");

    // One seedling: a stem drawn from the soil up, and two leaves that open at its top
    function seedling(x, height, cls) {
        const top = 120 - height;
        return '<g class="sprout ' + cls + '">' +
            '<path class="sprout-stem" pathLength="1" d="M' + x + " 120 C " + (x - 4) + " " + (120 - height * 0.4) + ", " + (x + 4) + " " +
            (120 - height * 0.7) + ", " + x + " " + top + '"/>' +
            '<path class="sprout-leaf leaf-l" d="M' + x + " " + top + " C " + (x - 10) + " " + (top - 14) + ", " + (x - 30) + " " + (top - 12) +
            ", " + (x - 34) + " " + (top - 2) + " C " + (x - 26) + " " + (top + 6) + ", " + (x - 10) + " " + (top + 6) + ", " + x + " " + top + ' Z"' +
            ' style="transform-origin:' + x + "px " + top + 'px"/>' +
            '<path class="sprout-leaf leaf-r" d="M' + x + " " + top + " C " + (x + 10) + " " + (top - 14) + ", " + (x + 30) + " " + (top - 12) +
            ", " + (x + 34) + " " + (top - 2) + " C " + (x + 26) + " " + (top + 6) + ", " + (x + 10) + " " + (top + 6) + ", " + x + " " + top + ' Z"' +
            ' style="transform-origin:' + x + "px " + top + 'px"/>' +
            "</g>";
    }

    function build() {
        const splash = document.createElement("div");
        splash.className = "splash";
        splash.setAttribute("role", "status");
        splash.setAttribute("aria-label", "Opening " + name);
        splash.innerHTML =
            '<button type="button" class="splash-skip">Skip</button>' +
            '<div class="splash-inner">' +
            '<svg class="splash-garden" viewBox="0 0 240 140" aria-hidden="true">' +
            seedling(70, 42, "s1") + seedling(120, 66, "s2") + seedling(170, 50, "s3") +
            '<path class="splash-soil" d="M18 122 Q120 112 222 122 L222 132 Q120 124 18 132 Z"/>' +
            "</svg>" +
            '<h1 class="splash-brand"></h1>' +
            "</div>";
        splash.querySelector(".splash-brand").textContent = name;
        document.body.insertBefore(splash, document.body.firstChild);

        let ended = false, loaded = document.readyState === "complete", shown = false;
        function finish() {
            if (ended) return;
            ended = true;
            splash.classList.add("done");
            root.classList.remove("splash-on");
            document.removeEventListener("keydown", onKey);
            setTimeout(function () { splash.remove(); }, 550);
        }
        function onKey(e) { if (e.key === "Escape") finish(); }
        splash.querySelector(".splash-skip").addEventListener("click", finish);
        document.addEventListener("keydown", onKey);

        if (calm) splash.classList.add("calm");
        requestAnimationFrame(function () { splash.classList.add("play"); });
        setTimeout(function () {
            shown = true;
            if (loaded) finish();
            else splash.classList.add("wait");   // still loading: the seedlings sway until it is ready
        }, SHOWN_MS);
        window.addEventListener("load", function () {
            loaded = true;
            if (shown) finish();
        });
        setTimeout(finish, MAX_MS);
    }

    if (document.body) build();
    else document.addEventListener("DOMContentLoaded", build);
})();
