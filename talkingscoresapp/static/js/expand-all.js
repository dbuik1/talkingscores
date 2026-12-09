// API: <button type="button" data-expand-all="SELECTOR" hidden>Open all</button> opens or closes every <details> inside the element SELECTOR matches.
(function () {
    "use strict";

    function setUp(button) {
        var container = document.querySelector(button.getAttribute("data-expand-all"));
        // A page that loads the script twice still sets each button up once.
        if (!container || button.hasAttribute("data-expand-ready")) {
            return;
        }
        button.setAttribute("data-expand-ready", "");

        function disclosures() {
            return Array.prototype.slice.call(container.querySelectorAll("details"));
        }

        function allOpen() {
            var list = disclosures();
            return list.length > 0 && list.every(function (details) {
                return details.open;
            });
        }

        // The label names what the next press does, so it reads "Close all" only
        // while every disclosure is open.
        function sync() {
            var open = allOpen();
            button.textContent = open ? "Close all" : "Open all";
            button.setAttribute("aria-expanded", open ? "true" : "false");
        }

        button.addEventListener("click", function () {
            var open = !allOpen();
            disclosures().forEach(function (details) {
                details.open = open;
            });
            sync();
        });

        // A toggle event does not bubble, so it is caught on the way down.
        container.addEventListener("toggle", sync, true);

        sync();
        button.hidden = false;
    }

    function start() {
        Array.prototype.forEach.call(document.querySelectorAll("button[data-expand-all]"), setUp);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start);
    } else {
        start();
    }
})();
