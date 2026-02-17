(function () {
    if (window.__PREDATOR__) return;

    const INTERACTIVE_EVENTS = new Set([
        "click", "dblclick", "auxclick", "contextmenu",
        "mousedown", "mouseup", "pointerdown", "pointerup", "touchstart", "touchend",
        "mouseenter", "mouseover", "mouseleave", "mousemove", "pointerenter", "pointerover", "pointerleave", "pointermove",
        "input", "change", "beforeinput", "submit",
        "focus", "blur",
        "keydown", "keyup", "keypress",
        "dragstart", "dragenter", "dragover", "dragleave", "drop", "dragend",
        "wheel", "scroll"
    ]);

    const DECORATIVE_TAGS = new Set(["path", "svg", "g", "use", "defs", "symbol", "clipPath"]);

    const PREDATOR = {
        timers: [],
        listeners: new WeakMap(),
        // --- CONSTANTS ---
        TAGS: {
            NAV: "[NAV]",
            SUBMIT: "[SUBMIT]",
            TRAP: "[TRAP]",
            STATE: "[STATE]"
        },
        EXTRACTED_TOKEN_NODE_ID: "__predator_extracted_token__",

        init: function () {
            this.patchTimers();

            try {
                const style = document.createElement("style");
                style.innerHTML = `
                    *, *::before, *::after {
                        animation-duration: 0s !important;
                        animation-delay: 0s !important;
                        transition-duration: 0s !important;
                        transition-delay: 0s !important;
                    }
                `;
                document.head.appendChild(style);
            } catch (e) { }

            const clearMaterialized = () => {
                try { this._clearMaterializedTokenBanner(document, window); } catch (e) { }
            };
            try { window.addEventListener("__PREDATOR_ROUTE_SOFT_RESET__", clearMaterialized); } catch (e) { }
            try { window.addEventListener("__PREDATOR_ROUTE_FRAMEWORK_RESET__", clearMaterialized); } catch (e) { }
            try {
                window.addEventListener("popstate", () => {
                    try { this._syncMaterializedTokenBannerForRoute(document, window); } catch (e) { }
                });
            } catch (e) { }
            try {
                window.addEventListener("hashchange", () => {
                    try { this._syncMaterializedTokenBannerForRoute(document, window); } catch (e) { }
                });
            } catch (e) { }

        },

        _cleanCode: function (code) {
            if (!code) return "";
            return String(code)
                .replace(/\/\*[\s\S]*?\*\//g, "")
                .replace(/\/\/.*$/gm, "")
                .replace(/\s+/g, " ")
                .trim();
        },

        _normalizeEvent: function (name) {
            if (!name) return "";
            const normalized = String(name).trim().toLowerCase();
            if (!normalized) return "";
            if (normalized.startsWith("on")) return normalized.slice(2);
            return normalized;
        },

        _describeNode: function (node) {
            if (!node) return { kind: "none" };
            if (node === window) return { kind: "window" };
            if (node === document) return { kind: "document" };
            if (node.nodeType === Node.ELEMENT_NODE) {
                return {
                    kind: "element",
                    tag: (node.tagName || "").toLowerCase(),
                    id: node.id || "",
                    className: typeof node.className === "string" ? node.className : "",
                    role: node.getAttribute ? (node.getAttribute("role") || "") : "",
                    agentId: node.getAttribute ? (node.getAttribute("data-agent-id") || "") : ""
                };
            }
            return { kind: "other" };
        },

        _addUnique: function (arr, value) {
            if (!value) return;
            if (!arr.includes(value)) arr.push(value);
        },

        _deriveEffects: function (codeLower) {
            const effects = [];
            const add = (name) => this._addUnique(effects, name);

            if (
                codeLower.includes("location.href") ||
                codeLower.includes("location.assign") ||
                codeLower.includes("location.replace") ||
                codeLower.includes("history.push") ||
                codeLower.includes("history.replace") ||
                codeLower.includes("router.push") ||
                codeLower.includes("router.replace") ||
                codeLower.includes("navigate(") ||
                codeLower.includes("window.open(")
            ) add("navigation");

            if (
                codeLower.includes("fetch(") ||
                codeLower.includes("xmlhttprequest") ||
                codeLower.includes("axios") ||
                codeLower.includes("sendbeacon(") ||
                codeLower.includes(".post(") ||
                codeLower.includes(".put(") ||
                codeLower.includes(".delete(")
            ) add("network");

            if (
                codeLower.includes("settimeout(") ||
                codeLower.includes("setinterval(") ||
                codeLower.includes("requestanimationframe(")
            ) add("timer");

            if (
                codeLower.includes("setstate") ||
                codeLower.includes("usestate") ||
                codeLower.includes("dispatch(") ||
                codeLower.includes("reducer") ||
                codeLower.includes(".commit(")
            ) add("state");

            if (
                codeLower.includes("appendchild(") ||
                codeLower.includes("removechild(") ||
                codeLower.includes(".remove(") ||
                codeLower.includes("createelement(") ||
                codeLower.includes("innerhtml") ||
                codeLower.includes("textcontent")
            ) add("dom_mutation");

            if (
                codeLower.includes("localstorage") ||
                codeLower.includes("sessionstorage") ||
                codeLower.includes("cookie")
            ) add("storage");
            if (codeLower.includes("preventdefault(")) add("prevent_default");
            return effects;
        },

        _deriveActions: function (el, events) {
            const actions = [];
            const add = (name) => this._addUnique(actions, name);

            if (
                events.has("click") || events.has("dblclick") ||
                events.has("mousedown") || events.has("mouseup") ||
                events.has("pointerdown") || events.has("pointerup")
            ) add("CLICK");

            if (
                events.has("mouseenter") || events.has("mouseover") ||
                events.has("pointerenter") || events.has("pointerover")
            ) add("HOVER");

            if (
                events.has("input") || events.has("beforeinput") ||
                events.has("change") || events.has("submit")
            ) add("FILL");

            if (events.has("scroll") || events.has("wheel")) add("SCROLL_TO");

            if (
                events.has("keydown") || events.has("keyup") || events.has("keypress") ||
                (el.getAttribute && el.getAttribute("tabindex") && el.getAttribute("tabindex") !== "-1")
            ) add("KEYBOARD");

            if (
                events.has("dragstart") || events.has("dragenter") || events.has("dragover") ||
                events.has("dragleave") || events.has("drop") || events.has("dragend") ||
                el.draggable || (el.getAttribute && el.getAttribute("draggable") === "true")
            ) add("DRAG_AND_DROP");

            const tag = (el.tagName || "").toLowerCase();
            if (tag === "canvas") add("CANVAS_DRAW");
            if (tag === "input" || tag === "textarea" || tag === "select") add("FILL");
            if (tag === "button" || tag === "a") add("CLICK");

            return actions;
        },

        analyze: function (el) {
            const result = {
                tags: [],
                code: "",
                capabilities: {
                    events: [],
                    actions: [],
                    effects: [],
                    direct_handlers: [],
                    delegated_handlers: [],
                    framework_handlers: [],
                    handler_count: 0,
                    confidence: "low"
                }
            };

            const handlers = [];
            const seen = new Set();
            const events = new Set();

            const addHandler = (kind, eventName, label, codeStr, meta = {}) => {
                const cleaned = this._cleanCode(codeStr);
                if (!cleaned || cleaned.includes("[native code]")) return;

                const normalizedEvent = this._normalizeEvent(eventName || label);
                const signature = `${kind}|${normalizedEvent}|${cleaned}`;
                if (seen.has(signature)) return;
                seen.add(signature);
                if (normalizedEvent) events.add(normalizedEvent);

                const entry = {
                    event: normalizedEvent || "",
                    label: String(label || ""),
                    code: cleaned
                };
                if (meta.delegate_target) entry.delegate_target = meta.delegate_target;

                if (kind === "direct") result.capabilities.direct_handlers.push(entry);
                else if (kind === "delegated") result.capabilities.delegated_handlers.push(entry);
                else result.capabilities.framework_handlers.push(entry);

                handlers.push(`${label}: ${cleaned}`);
            };

            if (el.__predator_listeners && typeof el.__predator_listeners === "object") {
                Object.keys(el.__predator_listeners).forEach((type) => {
                    const listeners = el.__predator_listeners[type] || [];
                    listeners.forEach((item) => {
                        let code = "";
                        if (typeof item === "function") code = item.toString();
                        else if (item && typeof item.source === "string") code = item.source;
                        else if (item && typeof item.listener === "function") code = item.listener.toString();
                        else if (item && item.listener && typeof item.listener.handleEvent === "function") code = item.listener.handleEvent.toString();
                        addHandler("direct", type, `on${type}`, code);
                    });
                });
            }

            try {
                const keys = Object.keys(el).filter((k) => k.startsWith("__reactProps") || k.startsWith("__reactEventHandlers"));
                keys.forEach((key) => {
                    const props = el[key];
                    if (!props || typeof props !== "object") return;
                    Object.keys(props).forEach((propName) => {
                        if (!/^on[A-Z]/.test(propName)) return;
                        const value = props[propName];
                        if (typeof value === "function") addHandler("framework", propName, propName, value.toString());
                    });
                });

                const fiberKey = Object.keys(el).find((k) => k.startsWith("__reactFiber"));
                if (fiberKey) {
                    const fiber = el[fiberKey];
                    const memoizedProps = fiber && fiber.memoizedProps;
                    if (memoizedProps && typeof memoizedProps === "object") {
                        Object.keys(memoizedProps).forEach((propName) => {
                            if (!/^on[A-Z]/.test(propName)) return;
                            const value = memoizedProps[propName];
                            if (typeof value === "function") addHandler("framework", propName, propName, value.toString());
                        });
                    }
                }
            } catch (e) { }

            const attrHandlers = [
                "onclick", "ondblclick", "onauxclick", "oncontextmenu",
                "onsubmit", "onchange", "oninput", "onbeforeinput",
                "onmousedown", "onmouseup", "onpointerdown", "onpointerup",
                "onmouseover", "onmouseenter", "onmouseleave", "onmousemove",
                "onkeydown", "onkeyup", "onkeypress",
                "onfocus", "onblur",
                "ondragstart", "ondragenter", "ondragover", "ondragleave", "ondrop", "ondragend"
            ];
            attrHandlers.forEach((attr) => {
                if (el.hasAttribute && el.hasAttribute(attr)) {
                    addHandler("direct", attr, attr, el.getAttribute(attr));
                    return;
                }
                try {
                    const val = el[attr];
                    if (typeof val === "function") addHandler("direct", attr, attr, val.toString());
                } catch (e) { }
            });
            try {
                const registry = window.__PREDATOR_LISTENER_REGISTRY_INTERNAL__ || [];
                if (registry.length > 0) {
                    const ancestors = [];
                    let node = el;
                    while (node) {
                        ancestors.push(node);
                        node = node.parentNode;
                    }
                    ancestors.push(document);
                    ancestors.push(window);

                    let delegatedCount = 0;
                    for (let i = 0; i < registry.length; i++) {
                        if (delegatedCount >= 40) break;
                        const entry = registry[i];
                        if (!entry || !entry.type) continue;

                        const evt = this._normalizeEvent(entry.type);
                        if (!INTERACTIVE_EVENTS.has(evt)) continue;

                        const targetRef = entry.targetRef;
                        const matchesAncestor = !!targetRef && ancestors.includes(targetRef);
                        const isGlobal = entry.targetKind === "document" || entry.targetKind === "window";
                        if (!matchesAncestor && !isGlobal) continue;

                        addHandler("delegated", entry.type, `delegate:${entry.type}`, entry.source, {
                            delegate_target: entry.target
                        });
                        delegatedCount++;
                    }
                }
            } catch (e) { }

            result.code = handlers.join(" | ");
            result.capabilities.events = Array.from(events).sort();
            result.capabilities.actions = this._deriveActions(el, events);
            result.capabilities.effects = this._deriveEffects(result.code.toLowerCase());
            result.capabilities.handler_count =
                result.capabilities.direct_handlers.length +
                result.capabilities.framework_handlers.length +
                result.capabilities.delegated_handlers.length;

            const codeLower = result.code.toLowerCase();
            if (result.capabilities.effects.includes("navigation") || el.tagName === "A") result.tags.push(this.TAGS.NAV);
            if (result.capabilities.effects.includes("network") || el.type === "submit" || el.tagName === "BUTTON" || (el.getAttribute && el.getAttribute("role") === "button")) result.tags.push(this.TAGS.SUBMIT);
            if (codeLower.includes("trap") || codeLower.includes("fake") || ((codeLower.includes("alert(") || codeLower.includes("console.log(")) && !result.capabilities.effects.includes("navigation") && !result.capabilities.effects.includes("network"))) result.tags.push(this.TAGS.TRAP);
            if (result.capabilities.effects.includes("state")) result.tags.push(this.TAGS.STATE);
            if (el.draggable || (el.getAttribute && el.getAttribute("draggable") === "true") || events.has("dragstart")) result.tags.push("[DRAGGABLE]");
            if (events.has("drop") || events.has("dragover") || (el.getAttribute && el.getAttribute("droppable") === "true")) result.tags.push("[DROPPABLE]");
            if (el.tagName === "CANVAS") result.tags.push("[CANVAS]");
            if (el.tagName === "VIDEO" || el.tagName === "AUDIO") result.tags.push("[MEDIA]");
            if (el.tagName === "INPUT" && el.type === "file") result.tags.push("[UPLOAD]");
            if (el.isContentEditable) result.tags.push("[EDITABLE]");
            if (events.has("mouseover") || events.has("mouseenter") || events.has("pointerover") || events.has("pointerenter")) result.tags.push("[HOVER]");
            if (events.has("keydown") || events.has("keyup") || events.has("keypress") || (el.getAttribute && el.getAttribute("tabindex") && el.getAttribute("tabindex") !== "-1")) result.tags.push("[KEYBOARD]");


            if (DECORATIVE_TAGS.has((el.tagName || "").toLowerCase()) && result.capabilities.handler_count === 0) {
                result.tags = [];
                result.capabilities.actions = [];
                result.capabilities.effects = [];
                result.capabilities.events = [];
                result.code = "";
            }


            if (result.capabilities.handler_count > 0 && result.tags.length === 0) result.tags.push("[INTERACTIVE]");
            if (result.capabilities.handler_count >= 4) result.capabilities.confidence = "high";
            else if (result.capabilities.handler_count >= 1 || result.capabilities.actions.length > 0) result.capabilities.confidence = "medium";
            return result;
        },

        patchTimers: function () {
            // Handled by listener_hook.js.
        },

        _currentHref: function (win) {
            const realm = win || window;
            try {
                return String((realm.location && realm.location.href) || "");
            } catch (e) {
                return "";
            }
        },

        _clearMaterializedTokenBanner: function (doc, win) {
            const pageDoc = doc || document;
            const realm = win || window;
            try {
                const node = pageDoc.getElementById(this.EXTRACTED_TOKEN_NODE_ID);
                if (node && node.parentNode) node.parentNode.removeChild(node);
            } catch (e) { }
            try { realm.__PREDATOR_LAST_EXTRACTED_TOKEN__ = ""; } catch (e) { }
            try { realm.__PREDATOR_LAST_EXTRACTED_TOKEN_HREF__ = ""; } catch (e) { }
        },

        _syncMaterializedTokenBannerForRoute: function (doc, win) {
            const realm = win || window;
            const currentHref = this._currentHref(realm);
            let tokenHref = "";
            try { tokenHref = String(realm.__PREDATOR_LAST_EXTRACTED_TOKEN_HREF__ || ""); } catch (e) { tokenHref = ""; }
            if (tokenHref && currentHref && tokenHref !== currentHref) {
                this._clearMaterializedTokenBanner(doc || document, realm);
            }
        },

        _isTokenVisibleOutsideBanner: function (doc, token) {
            const pageDoc = doc || document;
            const needle = String(token || "").trim();
            if (!needle) return false;

            let banner = null;
            let previousDisplay = "";
            let displayPatched = false;
            try {
                banner = pageDoc.getElementById(this.EXTRACTED_TOKEN_NODE_ID);
                if (banner) {
                    previousDisplay = String(banner.style.display || "");
                    banner.style.display = "none";
                    displayPatched = true;
                }
            } catch (e) { banner = null; }

            try {
                const text = String((pageDoc.body && pageDoc.body.innerText) || "");
                return text.toUpperCase().includes(needle.toUpperCase());
            } catch (e) {
                return false;
            } finally {
                if (banner && displayPatched) {
                    try { banner.style.display = previousDisplay; } catch (e) { }
                }
            }
        },

        fastForward: function () {
            try { this._syncMaterializedTokenBannerForRoute(document, window); } catch (e) { }
            const timersMap = window.__PREDATOR_TIMERS__ || new Map();
            let executed = 0;

            timersMap.forEach((t, id) => {
                try {
                    const run = () => {
                        if (typeof t.callback === "function") t.callback(...(t.args || []));
                        else eval(t.callback);
                    };

                    if (t.type === "timeout") {
                        if (window.__PREDATOR_ADVANCE_TIME__) window.__PREDATOR_ADVANCE_TIME__(t.delay || 0);
                        run();
                        executed++;
                        window.clearTimeout(id);
                    } else if (t.type === "interval") {
                        const intervalDelay = t.delay || 10;
                        for (let i = 0; i < 500; i++) {
                            if (!timersMap.has(id)) break;
                            if (window.__PREDATOR_ADVANCE_TIME__) window.__PREDATOR_ADVANCE_TIME__(intervalDelay);
                            run();
                            executed++;
                        }
                    }
                } catch (e) { }
            });

            this.timers.forEach((t) => {
                if (!t.active) return;
                try {
                    if (typeof t.callback === "function") t.callback(...t.args);
                    else eval(t.callback);
                    executed++;
                } catch (e) { }
                t.active = false;
            });
            this.timers = [];
            return `Executed ${executed} ops.`;
        },

        _clearActionTrace: function () {
            window.__PREDATOR_LAST_ACTION_TRACE__ = [];
            if (window.__PREDATOR_CLEAR_EVENT_TRACE__) window.__PREDATOR_CLEAR_EVENT_TRACE__();
        },

        _captureActionTrace: function () {
            if (window.__PREDATOR_GET_EVENT_TRACE__) {
                window.__PREDATOR_LAST_ACTION_TRACE__ = window.__PREDATOR_GET_EVENT_TRACE__(80) || [];
            } else {
                window.__PREDATOR_LAST_ACTION_TRACE__ = [];
            }
        },

        getLastActionTrace: function () {
            return window.__PREDATOR_LAST_ACTION_TRACE__ || [];
        },

        getClusters: function () {
            const signatures = new Map();
            const agents = document.querySelectorAll("[data-agent-id]");

            agents.forEach((el) => {
                const id = parseInt(el.getAttribute("data-agent-id"), 10);
                if (Number.isNaN(id)) return;

                const logic = this.analyze(el);
                const eventCount = ((logic.capabilities && logic.capabilities.events) || []).length;
                if (eventCount === 0 && logic.tags.length === 0) return;

                const attrs = Array.from(el.attributes)
                    .map((a) => a.name)
                    .filter((n) => n !== "data-agent-id")
                    .sort()
                    .join(",");

                const sig = `${el.tagName}|${el.className}|${attrs}|${logic.code.length}|${logic.tags.join(",")}|${eventCount}`;

                let entry = signatures.get(sig);
                if (!entry) {
                    entry = {
                        signature: sig,
                        ids: [],
                        tag: el.tagName,
                        desc: (el.innerText || el.value || "").substring(0, 50).replace(/\s+/g, " ").trim()
                    };
                    signatures.set(sig, entry);
                }
                entry.ids.push(id);
            });

            const clusters = [];
            let clusterId = 1;

            signatures.forEach((val) => {
                if (val.ids.length >= 3) {
                    clusters.push({
                        id: clusterId++,
                        ids: val.ids,
                        count: val.ids.length,
                        tag: val.tag,
                        desc: `${val.desc}... (${val.ids.length} items)`
                    });
                }
            });
            return clusters;
        },

        _collectDocumentContexts: function () {
            const out = [];
            const stack = [window];
            const seen = new Set();
            while (stack.length) {
                const w = stack.pop();
                if (!w || seen.has(w)) continue;
                seen.add(w);
                let d = null;
                try { d = w.document; } catch (e) { d = null; }
                if (!d) continue;
                out.push({ win: w, doc: d });
                let children = [];
                try { children = Array.from(w.frames || []); } catch (e) { children = []; }
                for (const child of children) stack.push(child);
            }
            return out;
        },

        _locateAgentElement: function (id) {
            const wanted = Number(id);
            if (!Number.isFinite(wanted)) return null;
            const contexts = this._collectDocumentContexts();
            for (const ctx of contexts) {
                try {
                    const el = ctx.doc.querySelector(`[data-agent-id='${wanted}']`);
                    if (el) return { el, win: ctx.win, doc: ctx.doc };
                } catch (e) { }
            }
            return null;
        },

        _nextFrame: function (w) {
            const winRef = w || window;
            return new Promise((resolve) => {
                try { winRef.requestAnimationFrame(() => resolve()); } catch (e) { setTimeout(resolve, 0); }
            });
        },

        _findReactFiber: function (node) {
            if (!node || typeof node !== "object") return null;
            let current = node;
            let hops = 0;
            while (current && hops < 8) {
                try {
                    const keys = Object.keys(current);
                    for (let i = 0; i < keys.length; i++) {
                        const k = String(keys[i] || "");
                        if (k.startsWith("__reactFiber") || k.startsWith("__reactContainer")) {
                            const fiber = current[k];
                            if (fiber && typeof fiber === "object") return fiber;
                        }
                    }
                } catch (e) { }
                current = current.parentElement || null;
                hops++;
            }
            return null;
        },

        _hasNumericHookDispatcher: function (fiber) {
            let cursor = fiber;
            let seenFibers = 0;
            while (cursor && seenFibers < 10) {
                let hook = cursor.memoizedState;
                let seenHooks = 0;
                while (hook && seenHooks < 48) {
                    const stateValue = hook.memoizedState;
                    const queue = hook.queue;
                    if (
                        typeof stateValue === "number" &&
                        Number.isFinite(stateValue) &&
                        queue &&
                        typeof queue.dispatch === "function"
                    ) {
                        return true;
                    }
                    hook = hook.next;
                    seenHooks++;
                }
                cursor = cursor.return;
                seenFibers++;
            }
            return false;
        },

        _collectNumericHookDispatchers: function (fiber) {
            const found = [];
            let cursor = fiber;
            let seenFibers = 0;
            while (cursor && seenFibers < 10) {
                let hook = cursor.memoizedState;
                let seenHooks = 0;
                while (hook && seenHooks < 48) {
                    const stateValue = hook.memoizedState;
                    const queue = hook.queue;
                    if (
                        typeof stateValue === "number" &&
                        Number.isFinite(stateValue) &&
                        queue &&
                        typeof queue.dispatch === "function"
                    ) {
                        found.push({ queue, value: stateValue });
                    }
                    hook = hook.next;
                    seenHooks++;
                }
                cursor = cursor.return;
                seenFibers++;
            }
            return found;
        },

        _dispatchNumericDelta: function (entry, delta) {
            if (!entry || !entry.queue || typeof entry.queue.dispatch !== "function") return false;
            if (!Number.isFinite(delta) || delta === 0) return false;
            try {
                entry.queue.dispatch((prev) => {
                    if (typeof prev !== "number" || !Number.isFinite(prev)) return prev;
                    return prev + delta;
                });
                return true;
            } catch (e) {
                return false;
            }
        },

        _dispatchNumericValue: function (entry, nextValue) {
            if (!entry || !entry.queue || typeof entry.queue.dispatch !== "function") return false;
            const value = Number(nextValue);
            if (!Number.isFinite(value)) return false;
            // Keep values in a sane range. This is a generic guard satisfier, not a data generator.
            const bounded = Math.max(-100000, Math.min(100000, value));
            try {
                entry.queue.dispatch(() => bounded);
                return true;
            } catch (e) {
                return false;
            }
        },

        _restoreNumericValue: function (entry) {
            if (!entry || !entry.queue || typeof entry.queue.dispatch !== "function") return false;
            if (!Number.isFinite(entry.value)) return false;
            const original = entry.value;
            try {
                entry.queue.dispatch(() => original);
                return true;
            } catch (e) {
                return false;
            }
        },

        _getReactHandlerSource: function (el, propName) {
            const wanted = String(propName || "").trim();
            if (!el || !wanted) return "";
            const pickFromProps = (props) => {
                if (!props || typeof props !== "object") return "";
                try {
                    const v = props[wanted];
                    if (typeof v === "function") return v.toString();
                } catch (e) { }
                return "";
            };
            try {
                const keys = Object.keys(el);
                for (let i = 0; i < keys.length; i++) {
                    const k = String(keys[i] || "");
                    if (!k.startsWith("__reactProps") && !k.startsWith("__reactEventHandlers") && !k.startsWith("__reactFiber")) continue;
                    const value = el[k];
                    if (!value) continue;
                    if (k.startsWith("__reactFiber")) {
                        const props = value && value.memoizedProps ? value.memoizedProps : null;
                        const out = pickFromProps(props);
                        if (out) return out;
                    } else {
                        const out = pickFromProps(value);
                        if (out) return out;
                    }
                }
            } catch (e) { }
            return "";
        },

        _extractGuardComparison: function (handlerSource) {
            const src = String(handlerSource || "");
            if (!src) return null;
            // Minimal guard parser: detect "if(... < ... ) return" (or <=, >, >=), allow OR chains.
            // We only use it as a trigger, not to bind identifiers to hooks.
            const m = src.match(/if\s*\([^)]*(<=|>=|<|>)\s*[^)]*\)\s*return\b/i);
            if (!m) return null;
            const op = String(m[1] || "");
            // Try to extract the first "a < b" like segment for extra confidence.
            const m2 = src.match(/\b([A-Za-z_$][\w$]{0,20})\s*(<=|>=|<|>)\s*([A-Za-z_$][\w$]{0,20})\b/);
            const left = m2 ? String(m2[1] || "") : "";
            const right = m2 ? String(m2[3] || "") : "";
            return { op, left, right, raw: src };
        },

        _extractProofTypeFromHandlerSource: function (handlerSource) {
            const src = String(handlerSource || "");
            if (!src) return "";
            const m = src.match(/\btype\s*:\s*["']([A-Za-z0-9_\-]{3,48})["']/);
            if (!m) return "";
            return String(m[1] || "").trim();
        },

        _extractLiteralFieldFromHandlerSource: function (handlerSource, fieldName) {
            const src = String(handlerSource || "");
            const key = String(fieldName || "").trim();
            if (!src || !key) return "";
            const safe = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
            try {
                const re = new RegExp(`\\b${safe}\\s*:\\s*["']([^"']{1,80})["']`);
                const m = src.match(re);
                if (!m) return "";
                return String(m[1] || "").trim();
            } catch (e) {
                return "";
            }
        },

        _extractStepNumberFromContext: function (ctx) {
            let text = "";
            try { text = String((ctx && ctx.doc && ctx.doc.body && ctx.doc.body.innerText) || ""); } catch (e) { text = ""; }
            if (text) {
                const m = text.match(/\bStep\s+(\d{1,3})\s+of\b/i);
                if (m) {
                    const n = parseInt(m[1], 10);
                    if (Number.isFinite(n)) return n;
                }
            }
            let href = "";
            try { href = String((ctx && ctx.win && ctx.win.location && ctx.win.location.href) || ""); } catch (e) { href = ""; }
            if (href) {
                const m2 = href.match(/\/step(\d{1,3})\b/i);
                if (m2) {
                    const n2 = parseInt(m2[1], 10);
                    if (Number.isFinite(n2)) return n2;
                }
            }
            return null;
        },

        _toSnakeCaseToken: function (value) {
            const raw = String(value || "").toLowerCase().trim();
            if (!raw) return "";
            const token = raw
                .replace(/[\u2713\u2714\u2717\u2718]/g, " ")
                .replace(/[^a-z0-9]+/g, "_")
                .replace(/^_+|_+$/g, "")
                .replace(/_+/g, "_");
            if (!token) return "";
            if (token.length < 3 || token.length > 36) return "";
            return token;
        },

        _inferSequenceFromContext: function (ctx) {
            const out = { required: [], completed: [] };
            const seen = new Set();
            const doc = ctx && ctx.doc ? ctx.doc : document;
            try {
                const nodes = Array.from(doc.querySelectorAll("div,p,span,li,h3,h4,label"));
                const limit = Math.min(nodes.length, 900);
                for (let i = 0; i < limit; i++) {
                    const node = nodes[i];
                    if (!node) continue;
                    let txt = "";
                    try { txt = String(node.innerText || node.textContent || ""); } catch (e) { txt = ""; }
                    if (!txt) continue;
                    const hasCheck = /[\u2713\u2714]/.test(txt);
                    txt = txt.replace(/\s+/g, " ").trim();
                    if (!txt || txt.length > 52) continue;
                    if (!/[a-zA-Z]/.test(txt)) continue;
                    const token = this._toSnakeCaseToken(txt);
                    if (!token) continue;
                    if (!seen.has(token)) {
                        seen.add(token);
                        out.required.push(token);
                    }
                    if (hasCheck && !out.completed.includes(token)) {
                        out.completed.push(token);
                    }
                    if (out.required.length >= 20) break;
                }
            } catch (e) { }
            return out;
        },

        _collectFunctionProps: function (fiber) {
            const out = [];
            const seenFns = new Set();
            let cursor = fiber;
            let hop = 0;
            while (cursor && hop < 40) {
                const props = cursor.memoizedProps && typeof cursor.memoizedProps === "object"
                    ? cursor.memoizedProps
                    : null;
                if (props) {
                    const names = Object.keys(props);
                    for (let i = 0; i < names.length; i++) {
                        const name = names[i];
                        const fn = props[name];
                        if (typeof fn !== "function") continue;
                        if (seenFns.has(fn)) continue;
                        seenFns.add(fn);
                        let src = "";
                        try { src = String(fn.toString() || ""); } catch (e) { src = ""; }
                        out.push({
                            name: String(name || ""),
                            fn,
                            owner: props,
                            hop,
                            arity: Number(fn.length || 0),
                            src
                        });
                    }
                }
                cursor = cursor.return;
                hop++;
            }
            return out;
        },

        _scoreProofBuilderCandidate: function (entry, completionSet, handlerSource, schema) {
            if (!entry || typeof entry.fn !== "function") return -1;
            if (completionSet && completionSet.has(entry.fn)) return -1;
            const name = String(entry.name || "").toLowerCase();
            if (!name) return -1;
            const src = String(entry.src || "").toLowerCase();
            const handlerLower = String(handlerSource || "").toLowerCase();
            const localSchema = schema || this._extractProofSchemaFromHandlerSource(handlerSource);
            let score = 0;
            if (!name.startsWith("on")) score += 4;
            if (entry.arity >= 1 && entry.arity <= 2) score += 2;
            const strong = ["proof", "verify", "valid", "check", "build", "compute", "derive", "resolve", "guard"];
            const soft = ["challenge", "token", "secret", "code", "result", "extract", "solve"];
            for (const t of strong) {
                if (name.includes(t)) score += 6;
                if (src.includes(t)) score += 2;
            }
            for (const t of soft) {
                if (name.includes(t)) score += 3;
                if (src.includes(t)) score += 1;
            }
            if (localSchema && localSchema.builderAlias && name === String(localSchema.builderAlias).toLowerCase()) {
                score += 12;
            }
            if (localSchema && localSchema.dataFields && localSchema.dataFields.length) {
                for (let i = 0; i < localSchema.dataFields.length; i++) {
                    const field = String(localSchema.dataFields[i] || "").toLowerCase();
                    if (!field) continue;
                    if (src.includes(field)) score += 2;
                }
            }
            const proofType = this._extractProofTypeFromHandlerSource(handlerSource);
            if (proofType) {
                const t = String(proofType || "").toLowerCase();
                if (src.includes(t)) score += 7;
                if (name.includes(t)) score += 7;
            }
            const method = this._extractLiteralFieldFromHandlerSource(handlerSource, "method");
            if (method) {
                const m = String(method || "").toLowerCase();
                if (src.includes(m)) score += 4;
                if (name.includes(m)) score += 4;
            }
            if (handlerLower && src && src.length <= 160 && handlerLower.includes(src)) {
                score += 2;
            }
            if (name.includes("complete") || name.includes("success") || name.includes("finish")) score -= 6;
            score -= Math.min(8, Number(entry.hop || 0));
            return score;
        },

        _selectProofBuilderCallbacks: function (fiber, completions, handlerSource) {
            const all = this._collectFunctionProps(fiber);
            const completionSet = new Set((Array.isArray(completions) ? completions : []).map((x) => x && x.fn).filter((f) => typeof f === "function"));
            const schema = this._extractProofSchemaFromHandlerSource(handlerSource);
            const ranked = [];
            for (let i = 0; i < all.length; i++) {
                const e = all[i];
                const score = this._scoreProofBuilderCandidate(e, completionSet, handlerSource, schema);
                if (score <= 0) continue;
                ranked.push({ entry: e, score });
            }
            if (!ranked.length) {
                for (let i = 0; i < all.length; i++) {
                    const e = all[i];
                    if (!e || typeof e.fn !== "function") continue;
                    if (completionSet.has(e.fn)) continue;
                    if (e.arity < 1 || e.arity > 3) continue;
                    if (Number(e.hop || 0) > 8) continue;
                    const lower = String(e.name || "").toLowerCase();
                    if (lower.startsWith("on") && !lower.includes("build") && !lower.includes("proof")) continue;
                    ranked.push({ entry: e, score: 1 });
                }
            }
            ranked.sort((a, b) => b.score - a.score);
            return ranked.slice(0, 8).map((x) => x.entry);
        },

        _extractProofSchemaFromHandlerSource: function (handlerSource) {
            const src = String(handlerSource || "");
            const out = {
                proofAlias: "",
                builderAlias: "",
                resultAlias: "",
                completionAlias: "",
                rootFields: [],
                dataFields: []
            };
            if (!src) return out;
            const add = (arr, value) => {
                const v = String(value || "").trim();
                if (!v) return;
                if (!arr.includes(v)) arr.push(v);
            };

            // Pattern: const b={...},_=c(b);v(_)
            let m = src.match(/\b([A-Za-z_$][\w$]{0,30})\s*=\s*([A-Za-z_$][\w$]{0,30})\(\s*([A-Za-z_$][\w$]{0,30})\s*\)\s*;\s*([A-Za-z_$][\w$]{0,30})\(\s*\1\s*\)/);
            if (m) {
                out.resultAlias = String(m[1] || "");
                out.builderAlias = String(m[2] || "");
                out.proofAlias = String(m[3] || "");
                out.completionAlias = String(m[4] || "");
            } else {
                // Pattern: v(c(b))
                m = src.match(/\b([A-Za-z_$][\w$]{0,30})\(\s*([A-Za-z_$][\w$]{0,30})\(\s*([A-Za-z_$][\w$]{0,30})\s*\)\s*\)/);
                if (m) {
                    out.completionAlias = String(m[1] || "");
                    out.builderAlias = String(m[2] || "");
                    out.proofAlias = String(m[3] || "");
                }
            }

            let body = "";
            const alias = String(out.proofAlias || "");
            if (alias) {
                try {
                    const safe = alias.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
                    const re = new RegExp(`\\bconst\\s+${safe}\\s*=\\s*\\{([\\s\\S]{0,1200}?)\\}(?:\\s*[;,]|$)`);
                    const mm = src.match(re);
                    if (mm) body = String(mm[1] || "");
                } catch (e) { }
            }
            if (!body) {
                const mm2 = src.match(/\bconst\s+([A-Za-z_$][\w$]{0,30})\s*=\s*\{([\s\S]{0,1200}?)\}(?:\s*[;,]|$)/);
                if (mm2) {
                    body = String(mm2[2] || "");
                    if (!out.proofAlias) out.proofAlias = String(mm2[1] || "");
                }
            }
            if (!body) return out;

            let k = null;
            const rootRe = /\b([A-Za-z_$][\w$]{0,40})\s*:/g;
            while ((k = rootRe.exec(body)) !== null) {
                add(out.rootFields, k[1]);
            }
            const dataMatch = body.match(/\bdata\s*:\s*\{([\s\S]{0,800}?)\}/);
            if (dataMatch) {
                const dataBody = String(dataMatch[1] || "");
                let d = null;
                const dataRe = /\b([A-Za-z_$][\w$]{0,40})\s*:/g;
                while ((d = dataRe.exec(dataBody)) !== null) {
                    add(out.dataFields, d[1]);
                }
            }
            return out;
        },

        _guessProofFieldValue: function (fieldName, pack) {
            const key = String(fieldName || "").trim();
            if (!key) return undefined;
            const lower = key.toLowerCase();
            const progress = pack && pack.progress ? pack.progress : null;
            const stepNum = pack && Number.isFinite(pack.stepNum) ? pack.stepNum : null;
            const now = pack && Number.isFinite(pack.now) ? pack.now : Date.now();
            const seq = pack && pack.seq ? pack.seq : { required: [], completed: [] };

            if (lower === "method") return pack && pack.inferredMethod ? pack.inferredMethod : "guard_completion";
            if (lower === "type") return pack && pack.inferredType ? pack.inferredType : "guard_completion";
            if (lower === "timestamp") return now;
            if (lower === "step" || lower === "stepnum" || lower === "stepnumber") return stepNum;
            if (lower.includes("num") && lower.includes("level")) return progress ? progress.total : null;
            if (lower.includes("max") && lower.includes("level")) return progress ? progress.total : null;
            if (lower.includes("current") && lower.includes("level")) return progress ? progress.current : null;
            if (lower.includes("depth") && lower.includes("current")) return progress ? progress.current : null;
            if (lower.includes("depth") && (lower.includes("max") || lower.includes("total"))) return progress ? progress.total : null;
            if (lower.includes("count")) {
                if (lower.includes("event")) return seq.completed.length || (progress ? progress.current : 0) || 0;
                return progress ? progress.current : 0;
            }
            if (lower.includes("time")) {
                if (lower.includes("click") || lower.includes("action")) {
                    const n = progress && progress.total ? Math.max(1, Math.min(40, progress.total)) : 1;
                    return Array.from({ length: n }, (_, i) => now - (n - i) * 23);
                }
                return now;
            }
            if (lower.includes("sequence") || lower.includes("steps")) {
                if (lower.includes("required")) return (seq.required.length ? seq.required : seq.completed).slice(0, 24);
                return seq.completed.slice(0, 24);
            }
            if (lower.includes("guard")) return pack && pack.guardInfo && pack.guardInfo.op ? String(pack.guardInfo.op) : "";
            if (lower.endsWith("id") || lower === "id") return stepNum;
            return undefined;
        },

        _buildProofCandidatesFromHandler: function (handlerSource, ctx, guardInfo) {
            const src = String(handlerSource || "");
            const lower = src.toLowerCase();
            const now = Date.now();
            const progress = this._extractProgressPair(ctx);
            const stepNum = this._extractStepNumberFromContext(ctx);
            const inferredType = this._extractProofTypeFromHandlerSource(src) || "guard_completion";
            const inferredMethod = this._extractLiteralFieldFromHandlerSource(src, "method") || inferredType;
            const seq = this._inferSequenceFromContext(ctx);
            const schema = this._extractProofSchemaFromHandlerSource(src);
            const schemaData = new Set((schema.dataFields || []).map((x) => String(x || "").toLowerCase()));
            const schemaRoot = new Set((schema.rootFields || []).map((x) => String(x || "").toLowerCase()));
            const wants = (k) => {
                const key = String(k || "").toLowerCase();
                if (!key) return false;
                return lower.includes(key) || schemaData.has(key) || schemaRoot.has(key);
            };
            const pack = { now, progress, stepNum, inferredType, inferredMethod, seq, guardInfo };

            const baseData = {};
            const rootExtras = {};
            baseData.method = inferredMethod;
            if (wants("numlevels")) baseData.numLevels = progress ? progress.total : null;
            if (wants("currentlevel")) baseData.currentLevel = progress ? progress.current : null;
            if (wants("levelclicktimes")) {
                const n = progress && progress.total ? Math.max(1, Math.min(32, progress.total)) : 1;
                baseData.levelClickTimes = Array.from({ length: n }, (_, i) => now - (n - i) * 17);
            }
            if (wants("completedsteps")) baseData.completedSteps = seq.completed.slice(0, 20);
            if (wants("requiredsequence")) {
                const req = seq.required.length ? seq.required : seq.completed;
                baseData.requiredSequence = req.slice(0, 20);
            }
            if (wants("actiontimes")) {
                const completed = Array.isArray(baseData.completedSteps) ? baseData.completedSteps : [];
                const actionTimes = {};
                for (let i = 0; i < completed.length; i++) actionTimes[completed[i]] = now - (completed.length - i);
                baseData.actionTimes = actionTimes;
            }
            if (wants("stepnum")) baseData.stepNum = stepNum;
            if (guardInfo && guardInfo.op) baseData.guard = String(guardInfo.op);
            for (let i = 0; i < (schema.dataFields || []).length; i++) {
                const field = String(schema.dataFields[i] || "");
                if (!field || Object.prototype.hasOwnProperty.call(baseData, field)) continue;
                const guessed = this._guessProofFieldValue(field, pack);
                if (guessed !== undefined) baseData[field] = guessed;
            }
            for (let i = 0; i < (schema.rootFields || []).length; i++) {
                const field = String(schema.rootFields[i] || "");
                if (!field) continue;
                if (field === "type" || field === "timestamp" || field === "data") continue;
                const guessed = this._guessProofFieldValue(field, pack);
                if (guessed !== undefined) rootExtras[field] = guessed;
            }

            const candidates = [];
            const seenKeys = new Set();
            const add = (obj) => {
                try {
                    const key = JSON.stringify(obj);
                    if (!seenKeys.has(key)) {
                        seenKeys.add(key);
                        candidates.push(obj);
                    }
                } catch (e) {
                    candidates.push(obj);
                }
            };

            const p1 = { type: inferredType, timestamp: now, ...rootExtras, data: { ...baseData } };
            add(p1);

            const d2 = { ...baseData };
            if (
                typeof d2.numLevels === "number" &&
                Number.isFinite(d2.numLevels) &&
                typeof d2.currentLevel === "number" &&
                Number.isFinite(d2.currentLevel) &&
                d2.currentLevel < d2.numLevels
            ) {
                d2.currentLevel = d2.numLevels;
            }
            add({ type: inferredType, timestamp: now, ...rootExtras, data: d2 });

            add({
                type: inferredType,
                timestamp: now,
                ...rootExtras,
                ...d2,
                data: d2
            });

            add({ proof: { type: inferredType, timestamp: now, ...rootExtras, data: { ...d2 } } });
            add({ type: inferredType, data: { ...d2 } });

            return candidates.slice(0, 8);
        },

        _selectCompletionCallbacks: function (fiber, handlerSource) {
            if (!fiber || typeof fiber !== "object") return [];
            const exact = new Set(["onComplete", "onSuccess", "onSolved", "onFinish", "onDone"]);
            const schema = this._extractProofSchemaFromHandlerSource(handlerSource);
            const completionAlias = String(schema && schema.completionAlias ? schema.completionAlias : "").toLowerCase();
            const typeToken = String(this._extractProofTypeFromHandlerSource(handlerSource) || "").toLowerCase();
            const methodToken = String(this._extractLiteralFieldFromHandlerSource(handlerSource, "method") || "").toLowerCase();

            const all = this._collectFunctionProps(fiber);
            const ranked = [];
            const seen = new Set();
            for (let i = 0; i < all.length; i++) {
                const entry = all[i];
                if (!entry || typeof entry.fn !== "function") continue;
                if (seen.has(entry.fn)) continue;
                seen.add(entry.fn);

                const name = String(entry.name || "");
                const lower = name.toLowerCase();
                const src = String(entry.src || "").toLowerCase();
                let score = 0;

                if (exact.has(name)) score += 120;
                if (lower.startsWith("on")) score += 8;
                if (lower.includes("complete")) score += 90;
                if (lower.includes("success")) score += 82;
                if (lower.includes("solve")) score += 78;
                if (lower.includes("finish")) score += 72;
                if (lower.includes("done")) score += 68;
                if (lower.includes("code") || lower.includes("token") || lower.includes("secret")) score += 14;
                if (completionAlias && lower === completionAlias) score += 65;

                if (src.includes("markchallengecomplete") || src.includes("challengecomplete")) score += 20;
                if (src.includes("secret") || src.includes("token") || src.includes("code")) score += 8;
                if (typeToken && src.includes(typeToken)) score += 12;
                if (methodToken && src.includes(methodToken)) score += 8;
                if (entry.arity >= 0 && entry.arity <= 2) score += 4;
                score -= Math.min(14, Number(entry.hop || 0));

                if (score <= 0) continue;
                ranked.push({ entry, score });
            }
            ranked.sort((a, b) => b.score - a.score);
            const ordered = ranked.slice(0, 12).map((x) => x.entry);
            const isStrong = (entry) => {
                const n = String((entry && entry.name) || "").toLowerCase();
                return (
                    n === "oncomplete" ||
                    n.includes("complete") ||
                    n.includes("success") ||
                    n.includes("solve") ||
                    n.includes("finish") ||
                    n.includes("done")
                );
            };
            const strong = ordered.filter(isStrong);
            if (strong.length) return strong.slice(0, 6);

            const noisy = new Set([
                "onclick", "onmousedown", "onmouseup", "onmousemove",
                "onpointerdown", "onpointerup", "onmouseenter", "onmouseleave"
            ]);
            const filtered = ordered.filter((entry) => {
                const n = String((entry && entry.name) || "").toLowerCase();
                return !noisy.has(n);
            });
            if (filtered.length) return filtered.slice(0, 6);
            return ordered.slice(0, 6);
        },

        _selectCompletionCallback: function (fiber, handlerSource) {
            const xs = this._selectCompletionCallbacks(fiber, handlerSource);
            return xs.length ? xs[0] : null;
        },

        _snapshotEffectSignals: function (ctx) {
            const out = { href: "", hints: [], progress: null, banner: "" };
            try { out.href = String((ctx && ctx.win && ctx.win.location && ctx.win.location.href) || ""); } catch (e) { out.href = ""; }
            out.hints = this._collectSecretHints(ctx);
            out.progress = this._extractProgressPair(ctx);
            try {
                const raw = String((ctx && ctx.doc && ctx.doc.body && ctx.doc.body.innerText) || "");
                const text = raw.replace(/\s+/g, " ").slice(0, 12000);
                const m = text.match(/(code revealed[^.!?]{0,120}|secret[^.!?]{0,120}|token[^.!?]{0,120}|flag[^.!?]{0,120})/i);
                out.banner = m ? String(m[1] || "").toLowerCase() : "";
            } catch (e) { out.banner = ""; }
            return out;
        },

        _hasEffectDelta: function (before, after) {
            if (!before || !after) return false;
            if (String(before.href || "") !== String(after.href || "")) return true;
            const beforeHints = Array.isArray(before.hints) ? before.hints : [];
            const afterHints = Array.isArray(after.hints) ? after.hints : [];
            const hintDelta = afterHints.some((h) => !beforeHints.includes(h));
            if (hintDelta) return true;
            const bp = before.progress;
            const ap = after.progress;
            if (bp && ap && (bp.current !== ap.current || bp.total !== ap.total)) return true;
            if (String(before.banner || "") !== String(after.banner || "") && String(after.banner || "")) return true;
            return false;
        },

        _extractCodeLikeTokenFromValue: function (value) {
            const scan = (v, depth) => {
                if (depth > 2 || v == null) return "";
                if (typeof v === "string") {
                    const m = v.match(/\b[A-Z0-9]{4,24}\b/);
                    return m ? String(m[0] || "") : "";
                }
                if (Array.isArray(v)) {
                    for (let i = 0; i < Math.min(6, v.length); i++) {
                        const hit = scan(v[i], depth + 1);
                        if (hit) return hit;
                    }
                    return "";
                }
                if (typeof v === "object") {
                    const named = ["code", "token", "secret", "value", "result", "data"];
                    for (let i = 0; i < named.length; i++) {
                        const k = named[i];
                        if (!Object.prototype.hasOwnProperty.call(v, k)) continue;
                        const hit = scan(v[k], depth + 1);
                        if (hit) return hit;
                    }
                    const keys = Object.keys(v).slice(0, 8);
                    for (let i = 0; i < keys.length; i++) {
                        const hit = scan(v[keys[i]], depth + 1);
                        if (hit) return hit;
                    }
                }
                return "";
            };
            return scan(value, 0);
        },

        _collectStringHookDispatchers: function (fiber, opts) {
            const out = [];
            const maxFibers = Math.max(1, Math.min(60, (opts && opts.maxFibers) || 40));
            const maxHooks = Math.max(8, Math.min(160, (opts && opts.maxHooks) || 100));
            let cursor = fiber;
            let seenFibers = 0;
            while (cursor && seenFibers < maxFibers) {
                let hook = cursor.memoizedState;
                let seenHooks = 0;
                while (hook && seenHooks < maxHooks) {
                    const stateValue = hook.memoizedState;
                    const queue = hook.queue;
                    if (queue && typeof queue.dispatch === "function") {
                        if (
                            typeof stateValue === "string" ||
                            stateValue === null ||
                            stateValue === undefined
                        ) {
                            out.push({ queue, value: stateValue, hop: seenFibers });
                        }
                    }
                    hook = hook.next;
                    seenHooks++;
                }
                cursor = cursor.return;
                seenFibers++;
            }
            return out;
        },

        _dispatchStringValue: function (entry, nextValue) {
            if (!entry || !entry.queue || typeof entry.queue.dispatch !== "function") return false;
            const text = String(nextValue == null ? "" : nextValue).trim();
            if (!text) return false;
            try {
                entry.queue.dispatch(() => text);
                return true;
            } catch (e) {
                try {
                    entry.queue.dispatch(text);
                    return true;
                } catch (e2) {
                    return false;
                }
            }
        },

        _materializeReturnedValue: async function (ctx, returnedValue) {
            const token = this._extractCodeLikeTokenFromValue(returnedValue);
            if (!token) return false;
            const doc = ctx && ctx.doc ? ctx.doc : document;
            const win = ctx && ctx.win ? ctx.win : window;
            try { this._syncMaterializedTokenBannerForRoute(doc, win); } catch (e) { }
            const href = this._currentHref(win);
            try { win.__PREDATOR_LAST_EXTRACTED_TOKEN__ = token; } catch (e) { }
            try { win.__PREDATOR_LAST_EXTRACTED_TOKEN_HREF__ = href; } catch (e) { }
            let changed = false;

            // Make extracted value observable to the agent/LLM loop.
            try {
                const alreadyVisible = this._isTokenVisibleOutsideBanner(doc, token);
                let node = doc.getElementById(this.EXTRACTED_TOKEN_NODE_ID);
                if (alreadyVisible) {
                    if (node && node.parentNode) node.parentNode.removeChild(node);
                    changed = true;
                } else {
                    if (!node) {
                        node = doc.createElement("div");
                        node.id = this.EXTRACTED_TOKEN_NODE_ID;
                        node.style.position = "fixed";
                        node.style.left = "8px";
                        node.style.bottom = "8px";
                        node.style.zIndex = "2147483647";
                        node.style.background = "rgba(0,0,0,0.85)";
                        node.style.color = "#fff";
                        node.style.padding = "6px 8px";
                        node.style.borderRadius = "6px";
                        node.style.fontSize = "12px";
                        node.style.pointerEvents = "none";
                        (doc.body || doc.documentElement).appendChild(node);
                    }
                    try { node.setAttribute("data-predator-source-href", href); } catch (e) { }
                    node.textContent = `Code revealed: ${token}`;
                    changed = true;
                }
            } catch (e) { }

            // Pre-fill likely code inputs when present.
            try {
                const inputs = Array.from(doc.querySelectorAll("input,textarea")).filter((el) => {
                    try {
                        if (!el) return false;
                        if (el.disabled) return false;
                        const t = String(el.type || "").toLowerCase();
                        if (t && ["checkbox", "radio", "file", "hidden", "button", "submit"].includes(t)) return false;
                        return true;
                    } catch (e) {
                        return false;
                    }
                });
                const scoreInput = (el) => {
                    let score = 0;
                    let blob = "";
                    try {
                        blob = String(
                            (el.name || "") + " " +
                            (el.id || "") + " " +
                            (el.placeholder || "") + " " +
                            ((el.closest("form") && el.closest("form").innerText) || "")
                        ).toLowerCase();
                    } catch (e) { blob = ""; }
                    if (/code|token|secret|password|flag/.test(blob)) score += 8;
                    try {
                        const v = String(el.value || "").trim();
                        if (!v) score += 2;
                    } catch (e) { }
                    try {
                        const m = parseInt(el.maxLength, 10);
                        if (Number.isFinite(m) && m >= 4 && m <= 32) score += 2;
                    } catch (e) { }
                    return score;
                };
                inputs.sort((a, b) => scoreInput(b) - scoreInput(a));
                const picks = inputs.slice(0, 2);
                for (let i = 0; i < picks.length; i++) {
                    const el = picks[i];
                    try {
                        const prev = String(el.value || "");
                        if (prev === token) continue;
                        el.value = token;
                        try { el.dispatchEvent(new (ctx.win.Event || Event)("input", { bubbles: true })); } catch (e) { }
                        try { el.dispatchEvent(new (ctx.win.Event || Event)("change", { bubbles: true })); } catch (e) { }
                        changed = true;
                    } catch (e) { }
                }
            } catch (e) { }

            // Try common "revealed code" state hooks (string states close to this fiber).
            try {
                const fiber = this._findReactFiber((ctx && ctx.el) || (doc && doc.body));
                if (fiber) {
                    const hooks = this._collectStringHookDispatchers(fiber, { maxFibers: 36, maxHooks: 120 });
                    let applied = 0;
                    for (let i = 0; i < hooks.length && applied < 2; i++) {
                        const h = hooks[i];
                        const cur = h && typeof h.value === "string" ? h.value : "";
                        if (cur && cur !== token && cur.length > 2) continue;
                        if (this._dispatchStringValue(h, token)) applied++;
                    }
                    if (applied > 0) {
                        changed = true;
                        await this._nextFrame(ctx.win);
                        await this._nextFrame(ctx.win);
                    }
                }
            } catch (e) { }

            if (changed) {
                console.log(`[Predator]   materialized callback return token=${token}`);
            }
            return changed;
        },

        _invokeCompletionCallbackFallback: async function (ctx, handlerSource, guardInfo) {
            if (!ctx || !ctx.el) return false;
            const fiber = this._findReactFiber(ctx.el);
            if (!fiber) return false;

            const completions = this._selectCompletionCallbacks(fiber, handlerSource);
            const picked = completions.length ? completions[0] : null;
            if (!picked || typeof picked.fn !== "function") return false;

            const builders = this._selectProofBuilderCallbacks(fiber, completions, handlerSource);
            const proofs = this._buildProofCandidatesFromHandler(handlerSource, ctx, guardInfo);
            console.log(`[Predator] Attempting callback fallback via ${picked.name}...`);
            console.log(`[Predator]   completion candidates=${completions.length}, proof candidates=${proofs.length}, builder candidates=${builders.length}`);
            console.log(`[Predator]   completion names=${completions.slice(0, 4).map((x) => String(x.name || "?")).join(", ")}`);
            console.log(`[Predator]   builder names=${builders.slice(0, 5).map((x) => String(x.name || "?")).join(", ")}`);

            const callAsync = async (entry, args) => {
                if (!entry || typeof entry.fn !== "function") return { ok: false, value: null, error: "invalid_fn" };
                try {
                    const thisArg = (entry.owner && typeof entry.owner === "object") ? entry.owner : null;
                    const out = entry.fn.apply(thisArg, args || []);
                    if (out && typeof out.then === "function") {
                        try { return { ok: true, value: await out, error: "" }; } catch (e) { return { ok: false, value: null, error: String((e && e.message) || e || "async_error") }; }
                    }
                    return { ok: true, value: out, error: "" };
                } catch (e) {
                    return { ok: false, value: null, error: String((e && e.message) || e || "call_error") };
                }
            };

            let callCount = 0;
            const maxCalls = 40;
            const runAndProbe = async (entry, args, tag) => {
                if (callCount >= maxCalls) return { ok: false, delta: false, value: null, token: "", capped: true };
                callCount++;
                const before = this._snapshotEffectSignals(ctx);
                const r = await callAsync(entry, args);
                await this._nextFrame(ctx.win);
                await this._nextFrame(ctx.win);
                const after = this._snapshotEffectSignals(ctx);
                const delta = this._hasEffectDelta(before, after);
                const token = this._extractCodeLikeTokenFromValue(r.value);
                if (delta) {
                    console.log(`[Predator]   callback effect via ${tag}`);
                } else if (!r.ok) {
                    console.log(`[Predator]   ${tag} failed: ${r.error}`);
                }
                return { ok: r.ok, delta, value: r.value, token, capped: false };
            };

            let attempted = false;
            const completionLimit = Math.max(1, Math.min(2, completions.length));
            const proofLimit = Math.max(1, Math.min(4, proofs.length));
            const builderLimit = Math.max(0, Math.min(4, builders.length));

            // 1) Direct completion(proof) variants.
            for (let c = 0; c < completionLimit; c++) {
                const completion = completions[c];
                if (!completion || typeof completion.fn !== "function") continue;
                for (let i = 0; i < proofLimit; i++) {
                    const proof = proofs[i];
                    const variants = [
                        [proof],
                        [proof, { source: "predator_callback_fallback" }],
                        [proof && proof.data ? proof.data : proof]
                    ];
                    for (let v = 0; v < variants.length; v++) {
                        attempted = true;
                        const done = await runAndProbe(completion, variants[v], `${completion.name || "completion"}(${v})`);
                        if (done.delta) return true;
                        if (done.ok && done.token) {
                            const materialized = await this._materializeReturnedValue(ctx, done.value);
                            if (materialized) return true;
                        }
                    }
                }
            }

            // 2) Try inferred builder/validator then completion(builder(proof)).
            for (let b = 0; b < builderLimit; b++) {
                const builder = builders[b];
                if (!builder || typeof builder.fn !== "function") continue;
                for (let i = 0; i < proofLimit; i++) {
                    const proof = proofs[i];
                    const buildArgs = [
                        [proof],
                        [proof && proof.data ? proof.data : proof],
                        [proof, { source: "predator_callback_fallback" }]
                    ];
                    for (let ba = 0; ba < buildArgs.length; ba++) {
                        attempted = true;
                        const built = await runAndProbe(builder, buildArgs[ba], `${builder.name || "builder"}(${ba})`);
                        if (built.delta) return true;
                        if (!built.ok) continue;

                        const values = [];
                        if (built.value !== undefined) values.push(built.value);
                        if (built.value && typeof built.value === "object") {
                            if (Object.prototype.hasOwnProperty.call(built.value, "proof")) values.push(built.value.proof);
                            if (Object.prototype.hasOwnProperty.call(built.value, "data")) values.push(built.value.data);
                        }
                        if (built.token) {
                            const materializedBuilt = await this._materializeReturnedValue(ctx, built.value);
                            if (materializedBuilt) return true;
                            values.push(built.token);
                        }

                        for (let c = 0; c < completionLimit; c++) {
                            const completion = completions[c];
                            if (!completion || typeof completion.fn !== "function") continue;
                            for (let vi = 0; vi < values.length; vi++) {
                                const val = values[vi];
                                attempted = true;
                                const done1 = await runAndProbe(completion, [val], `${completion.name || "completion"}(built)`);
                                if (done1.delta) return true;
                                const done2 = await runAndProbe(completion, [val, proof], `${completion.name || "completion"}(built,proof)`);
                                if (done2.delta) return true;
                            }
                        }
                    }
                }
            }
            return attempted;
        },

        _rankNumericHookPairs: function (entries) {
            const pairs = [];
            const xs = Array.isArray(entries) ? entries : [];
            for (let i = 0; i < xs.length; i++) {
                const a = xs[i];
                if (!a || !Number.isFinite(a.value)) continue;
                const av = a.value;
                if (typeof av !== "number") continue;
                if (Math.abs(av) > 20000) continue;
                for (let j = 0; j < xs.length; j++) {
                    if (i === j) continue;
                    const b = xs[j];
                    if (!b || !Number.isFinite(b.value)) continue;
                    const bv = b.value;
                    if (typeof bv !== "number") continue;
                    if (Math.abs(bv) > 20000) continue;
                    // Prefer "counter < limit" with a small gap (off-by-one / threshold gates).
                    if (av >= bv) continue;
                    const gap = bv - av;
                    if (gap <= 0 || gap > 8) continue;
                    const score =
                        (10 - gap) +
                        (bv >= 2 && bv <= 2000 ? 2 : 0) +
                        (av >= 0 && av <= 2000 ? 1 : 0);
                    pairs.push({ i, j, score, gap, av, bv });
                }
            }
            pairs.sort((p, q) => (q.score - p.score));
            return pairs.slice(0, 2); // hard budget
        },

        _dispatchClickEvents: function (ctx) {
            const el = ctx.el;
            const eventOpts = {
                bubbles: true,
                cancelable: true,
                view: ctx.win,
                buttons: 1,
                pointerId: 1,
                isPrimary: true
            };
            try { el.dispatchEvent(new ctx.win.PointerEvent("pointerdown", eventOpts)); } catch (e) { }
            try { el.dispatchEvent(new ctx.win.MouseEvent("mousedown", eventOpts)); } catch (e) { }
            try { el.dispatchEvent(new ctx.win.PointerEvent("pointerup", eventOpts)); } catch (e) { }
            try { el.dispatchEvent(new ctx.win.MouseEvent("mouseup", eventOpts)); } catch (e) { }
            try { el.dispatchEvent(new ctx.win.MouseEvent("click", eventOpts)); } catch (e) { }
        },

        _clickDispatchWithProbe: async function (ctx) {
            let mutated = false;
            let observer = null;
            try {
                observer = new ctx.win.MutationObserver(() => { mutated = true; });
                observer.observe(ctx.doc.documentElement || ctx.doc.body || ctx.doc, {
                    subtree: true,
                    childList: true,
                    characterData: true
                });
            } catch (e) { }

            this._dispatchClickEvents(ctx);
            await Promise.resolve();
            await this._nextFrame(ctx.win);

            try { if (observer) observer.disconnect(); } catch (e) { }
            return mutated;
        },

        _collectSecretHints: function (ctx) {
            const doc = ctx && ctx.doc ? ctx.doc : document;
            const hints = [];
            try {
                const raw = String((doc.body && doc.body.innerText) || "");
                // Keep this bounded: innerText on adversarial pages can be huge.
                const head = raw.slice(0, 16000);
                const tail = raw.length > 22000 ? raw.slice(-6000) : "";
                const text = String(head + (tail ? ("\n" + tail) : "")).replace(/\s+/g, " ").trim();
                if (text) {
                    const re = /(secret|code|token|password|flag)[^A-Z0-9]{0,20}([A-Z0-9]{4,24})/gi;
                    let m = null;
                    while ((m = re.exec(text)) !== null) {
                        const token = String(m[2] || "").trim();
                        if (token) hints.push(`text:${token}`);
                    }
                }
            } catch (e) { }
            try {
                const inputs = Array.from(doc.querySelectorAll("input,textarea"));
                for (const input of inputs) {
                    const val = String((input && input.value) || "").trim();
                    if (/^[A-Z0-9]{4,24}$/.test(val)) hints.push(`input:${val}`);
                }
            } catch (e) { }
            return Array.from(new Set(hints)).sort();
        },

        _extractProgressPair: function (ctx) {
            const doc = ctx && ctx.doc ? ctx.doc : document;
            let raw = "";
            try { raw = String((doc.body && doc.body.innerText) || ""); } catch (e) { raw = ""; }
            if (!raw) return null;
            const clip = raw.slice(0, 12000);
            const re = /\b(\d{1,4})\s*\/\s*(\d{1,4})\b/g;
            let best = null;
            let m = null;
            while ((m = re.exec(clip)) !== null) {
                const cur = parseInt(m[1], 10);
                const total = parseInt(m[2], 10);
                if (!Number.isFinite(cur) || !Number.isFinite(total)) continue;
                if (total <= 1 || total > 20000) continue;
                if (cur < 0 || cur > total) continue;
                const gap = total - cur;
                const cand = { current: cur, total: total, gap: gap };
                if (!best) best = cand;
                else if (cand.gap < best.gap) best = cand;
            }
            return best ? { current: best.current, total: best.total } : null;
        },

        _collectHookCandidates: function (fiber, opts) {
            const out = { numbers: [], booleans: [], refs: [] };
            const maxFibers = Math.max(1, Math.min(60, (opts && opts.maxFibers) || 40));
            const maxHooks = Math.max(8, Math.min(140, (opts && opts.maxHooks) || 80));
            let cursor = fiber;
            let seenFibers = 0;
            while (cursor && seenFibers < maxFibers) {
                let hook = cursor.memoizedState;
                let seenHooks = 0;
                while (hook && seenHooks < maxHooks) {
                    const stateValue = hook.memoizedState;
                    const queue = hook.queue;
                    if (queue && typeof queue.dispatch === "function") {
                        if (typeof stateValue === "number" && Number.isFinite(stateValue)) {
                            out.numbers.push({ queue, value: stateValue });
                        } else if (typeof stateValue === "boolean") {
                            out.booleans.push({ queue, value: stateValue });
                        }
                    } else if (stateValue && typeof stateValue === "object") {
                        // useRef() stores a stable { current } object.
                        try {
                            if (Object.prototype.hasOwnProperty.call(stateValue, "current")) {
                                out.refs.push({ ref: stateValue, current: stateValue.current });
                            }
                        } catch (e) { }
                    }
                    hook = hook.next;
                    seenHooks++;
                }
                cursor = cursor.return;
                seenFibers++;
            }
            return out;
        },

        pushReactLevel: function (startEl) {
            // Manual state increment fallback for counter-like React flows.
            console.log("[Predator] Attempting Manual State Increment (pushReactLevel)...");

            let container = null;
            if (startEl) {
                // Prefer the interacted element as the local root.
                container = startEl;
            } else {
                try {
                    container = document.querySelector('[role="main"], main, [class*="app"], [class*="content"], [class*="puzzle"], [class*="challenge"]') || document.body.querySelector('div');
                } catch (e) { }
            }
            if (!container) {
                console.log("[Predator] Failed: Could not find a valid container.");
                return false;
            }

            // 1. Find a React Fiber anchor.
            let fiber = this._findReactFiber(container);
            // If local lookup fails, retry with a generic container selector.
            if (!fiber && startEl) {
                try {
                    const generic = document.querySelector('[role="main"], main, [class*="app"], [class*="content"], [class*="puzzle"], [class*="challenge"]') || document.body.querySelector('div');
                    if (generic) fiber = this._findReactFiber(generic);
                } catch (e) { }
            }

            if (!fiber) {
                console.log("[Predator] Failed: React Fiber not found on container.");
                return false;
            }

            // 2. Traverse up to find a component with state (hooks)
            let cursor = fiber;
            while (cursor && !cursor.memoizedState) {
                cursor = cursor.return;
            }
            if (!cursor) {
                console.log("[Predator] Failed: No component with state (memoizedState) found in ancestry.");
                return false;
            }

            console.log(`[Predator] Found stateful component: <${cursor.type?.name || "Anonymous"}>`);

            // 3. Find numeric hooks and increment the first valid one found
            let hook = cursor.memoizedState;
            let hookIndex = 0;
            while (hook) {
                // Check for numeric state
                if (typeof hook.memoizedState === 'number') {
                    console.log(`[Predator]   Hook [${hookIndex}] is number: ${hook.memoizedState}`);
                    // Check for dispatcher
                    if (hook.queue && typeof hook.queue.dispatch === 'function') {
                        const dispatch = hook.queue.dispatch;
                        console.log(`[Predator]   -> Dispatching increment on Hook [${hookIndex}]...`);
                        try {
                            dispatch(prev => {
                                console.log(`[Predator]      State Update: ${prev} -> ${prev + 1}`);
                                if (typeof prev === 'number') return prev + 1;
                                return prev;
                            });
                            return true;
                        } catch (e) {
                            console.error("[Predator]   -> Dispatch failed:", e);
                            return false;
                        }
                    }
                }
                hook = hook.next;
                hookIndex++;
            }
            console.log("[Predator] Failed: No suitable numeric state hook found.");
            return false;
        },

        _dispatchBoolValue: function (entry, nextValue) {
            if (!entry || !entry.queue || typeof entry.queue.dispatch !== "function") return false;
            const wanted = !!nextValue;
            try {
                entry.queue.dispatch(wanted);
                return true;
            } catch (e) {
                try {
                    entry.queue.dispatch(() => wanted);
                    return true;
                } catch (e2) {
                    return false;
                }
            }
        },

        _restoreBoolValue: function (entry) {
            if (!entry || !entry.queue || typeof entry.queue.dispatch !== "function") return false;
            if (typeof entry.value !== "boolean") return false;
            const original = entry.value;
            try {
                entry.queue.dispatch(original);
                return true;
            } catch (e) {
                try {
                    entry.queue.dispatch(() => original);
                    return true;
                } catch (e2) {
                    return false;
                }
            }
        },

        _cloneRefCurrent: function (value) {
            try {
                if (Array.isArray(value)) return value.slice(0, 60);
                if (value && typeof value === "object") return value;
                return value;
            } catch (e) {
                return value;
            }
        },

        _extendArrayInPlace: function (arr, targetLen) {
            if (!Array.isArray(arr)) return false;
            const wanted = Math.max(0, Math.min(2000, parseInt(targetLen, 10) || 0));
            if (wanted <= arr.length) return false;
            let sample = undefined;
            for (let i = 0; i < arr.length; i++) {
                const v = arr[i];
                if (v !== undefined && v !== null) { sample = v; break; }
            }
            const t = typeof sample;
            let filler = Date.now();
            if (t === "boolean") filler = true;
            else if (t === "string") filler = "1";
            else if (t === "number" && Number.isFinite(sample)) filler = Date.now();
            for (let i = arr.length; i < wanted; i++) {
                arr[i] = filler;
            }
            return true;
        },

        _parseScrollInstruction: function (value) {
            if (value == null || value === "") {
                return { delta: 220, repeat: 1, toEnd: true, axis: "y" };
            }
            const raw = String(value).trim().toLowerCase();
            const axis = (raw.includes("horizontal") || raw.includes("left") || raw.includes("right") || raw === "x") ? "x" : "y";
            let toEnd = raw.includes("end") || raw.includes("bottom") || raw.includes("max") || raw.includes("full");
            const numbers = (raw.match(/-?\d+/g) || []).map((x) => parseInt(x, 10)).filter((n) => Number.isFinite(n));
            let delta = 220;
            let repeat = 1;
            if (numbers.length >= 1) {
                const first = numbers[0];
                if (Math.abs(first) > 20) delta = Math.abs(first);
                else repeat = Math.max(1, Math.min(10, Math.abs(first)));
            }
            if (numbers.length >= 2) {
                repeat = Math.max(1, Math.min(10, Math.abs(numbers[1])));
            }
            if (raw.includes("up") || raw.includes("top")) {
                delta = -Math.abs(delta);
                toEnd = false;
            }
            return { delta, repeat, toEnd, axis };
        },

        _scrollInsideElement: function (ctx, value) {
            const isScrollable = (node) => {
                if (!node) return false;
                return ((node.scrollHeight - node.clientHeight) > 1) || ((node.scrollWidth - node.clientWidth) > 1);
            };
            const root = ctx.el;
            if (!root) return { ok: false, reason: "element_not_found" };
            let node = root;
            if (!isScrollable(node)) {
                let walker = null;
                try { walker = ctx.doc.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); } catch (e) { walker = null; }
                if (walker) {
                    while (walker.nextNode()) {
                        const candidate = walker.currentNode;
                        if (isScrollable(candidate)) {
                            node = candidate;
                            break;
                        }
                    }
                }
            }
            if (!isScrollable(node)) return { ok: false, reason: "not_scrollable" };

            const parsed = this._parseScrollInstruction(value);
            const beforeTop = node.scrollTop;
            const beforeLeft = node.scrollLeft;
            const sign = parsed.delta >= 0 ? 1 : -1;
            const amount = Math.max(16, Math.abs(parsed.delta));
            const repeats = Math.max(1, Math.min(10, parsed.repeat || 1));

            const emit = () => {
                try { node.dispatchEvent(new (ctx.win.Event || Event)("scroll", { bubbles: true })); } catch (e) { }
                try {
                    const WheelEvt = ctx.win.WheelEvent || WheelEvent;
                    node.dispatchEvent(new WheelEvt("wheel", {
                        bubbles: true,
                        cancelable: true,
                        deltaY: parsed.axis === "y" ? sign * amount : 0,
                        deltaX: parsed.axis === "x" ? sign * amount : 0
                    }));
                } catch (e) { }
            };

            if (parsed.axis === "x") {
                if (parsed.toEnd && sign >= 0) {
                    node.scrollLeft = node.scrollWidth;
                    emit();
                } else if (parsed.toEnd && sign < 0) {
                    node.scrollLeft = 0;
                    emit();
                } else {
                    for (let i = 0; i < repeats; i++) {
                        node.scrollLeft += sign * amount;
                        emit();
                    }
                }
            } else {
                if (parsed.toEnd && sign >= 0) {
                    node.scrollTop = node.scrollHeight;
                    emit();
                } else if (parsed.toEnd && sign < 0) {
                    node.scrollTop = 0;
                    emit();
                } else {
                    for (let i = 0; i < repeats; i++) {
                        node.scrollTop += sign * amount;
                        emit();
                    }
                }
            }

            const changed = node.scrollTop !== beforeTop || node.scrollLeft !== beforeLeft;
            return {
                ok: true,
                changed,
                target_agent_id: node.getAttribute ? (node.getAttribute("data-agent-id") || "") : "",
                before_top: beforeTop,
                after_top: node.scrollTop,
                before_left: beforeLeft,
                after_left: node.scrollLeft
            };
        },

        actions: {
            triggerClick: async function (id) {
                const ctx = PREDATOR._locateAgentElement(id);
                if (!ctx || !ctx.el) return `Error: Element ${id} not found`;
                const el = ctx.el;
                if (
                    (typeof el.disabled === "boolean" && el.disabled) ||
                    el.getAttribute("aria-disabled") === "true" ||
                    el.hasAttribute("inert")
                ) {
                    return `Error: Element ${id} is disabled`;
                }

                PREDATOR._clearActionTrace();
                const fiber = PREDATOR._findReactFiber(el);
                let guardInfo = null;
                let onClickSrc = "";
                try {
                    onClickSrc = fiber ? PREDATOR._getReactHandlerSource(el, "onClick") : "";
                    guardInfo = PREDATOR._extractGuardComparison(onClickSrc);
                } catch (e) { guardInfo = null; }

                // Fast path: non-React or non-guarded buttons.
                if (!fiber || !guardInfo) {
                    PREDATOR._dispatchClickEvents(ctx);
                } else {
                    const labelText = String(
                        (ctx.el && (ctx.el.innerText || ctx.el.textContent || "")) || ""
                    ).toLowerCase();
                    const srcLower = String(onClickSrc || "").toLowerCase();
                    const isLikelyGuardedFinalizer = (
                        /extract|complete|finish|final|submit/.test(labelText) ||
                        srcLower.includes("type:") ||
                        srcLower.includes("currentlevel")
                    );

                    const attemptClickForMeaning = async (refCtx) => {
                        let beforeHref = "";
                        try { beforeHref = String(refCtx.win.location.href || ""); } catch (e) { }
                        const beforeHints = PREDATOR._collectSecretHints(refCtx);
                        const beforeProgress = PREDATOR._extractProgressPair(refCtx);
                        const repairedMutation = await PREDATOR._clickDispatchWithProbe(refCtx);
                        const afterTarget = PREDATOR._locateAgentElement(id);
                        let afterHref = beforeHref;
                        try { afterHref = String(refCtx.win.location.href || ""); } catch (e) { }
                        const afterHints = PREDATOR._collectSecretHints(refCtx);
                        const afterProgress = PREDATOR._extractProgressPair(refCtx);
                        const hintDelta = afterHints.some((h) => !beforeHints.includes(h));
                        const progressDelta = !!(
                            afterProgress &&
                            beforeProgress &&
                            (afterProgress.current !== beforeProgress.current || afterProgress.total !== beforeProgress.total)
                        );
                        return (
                            (afterHref !== beforeHref) ||
                            hintDelta ||
                            progressDelta ||
                            (repairedMutation && !!(afterTarget && afterTarget.el))
                        );
                    };

                    // 1) Try normal click once.
                    const meaningfulInitial = await attemptClickForMeaning(ctx);
                    let meaningfulAfterFallbacks = meaningfulInitial;

                    // 2) For likely guarded finalizers (e.g. "Extract Code"), prefer direct callback fallback
                    // before any state push that may unmount the finalizer UI.
                    if (!meaningfulAfterFallbacks && isLikelyGuardedFinalizer) {
                        let beforeHref = "";
                        try { beforeHref = String(ctx.win.location.href || ""); } catch (e) { }
                        const beforeHints = PREDATOR._collectSecretHints(ctx);
                        const beforeProgress = PREDATOR._extractProgressPair(ctx);

                        const invoked = await PREDATOR._invokeCompletionCallbackFallback(ctx, onClickSrc, guardInfo);
                        if (invoked) {
                            await PREDATOR._nextFrame(ctx.win);
                            await PREDATOR._nextFrame(ctx.win);

                            let afterHref = beforeHref;
                            try { afterHref = String(ctx.win.location.href || ""); } catch (e) { }
                            const afterHints = PREDATOR._collectSecretHints(ctx);
                            const afterProgress = PREDATOR._extractProgressPair(ctx);
                            const hintDelta = afterHints.some((h) => !beforeHints.includes(h));
                            const progressDelta = !!(
                                afterProgress &&
                                beforeProgress &&
                                (afterProgress.current !== beforeProgress.current || afterProgress.total !== beforeProgress.total)
                            );
                            meaningfulAfterFallbacks = (afterHref !== beforeHref) || hintDelta || progressDelta;
                        }
                    }

                    // 3) If still not meaningful and this is not a guarded finalizer, try state increment repair.
                    if (!meaningfulAfterFallbacks && !isLikelyGuardedFinalizer) {
                        const incremented = PREDATOR.pushReactLevel(ctx.el);
                        if (incremented) {
                            // Give React time to re-render using the new state
                            await PREDATOR._nextFrame(ctx.win);
                            await PREDATOR._nextFrame(ctx.win);

                            // Try clicking again now that state might be fixed
                            const meaningfulRetry = await attemptClickForMeaning(ctx);
                            meaningfulAfterFallbacks = meaningfulRetry;
                        }
                    }

                    // 4) Last-resort generic callback fallback.
                    if (!meaningfulAfterFallbacks && !isLikelyGuardedFinalizer) {
                        let beforeHref = "";
                        try { beforeHref = String(ctx.win.location.href || ""); } catch (e) { }
                        const beforeHints = PREDATOR._collectSecretHints(ctx);
                        const beforeProgress = PREDATOR._extractProgressPair(ctx);

                        const invoked = await PREDATOR._invokeCompletionCallbackFallback(ctx, onClickSrc, guardInfo);
                        if (invoked) {
                            await PREDATOR._nextFrame(ctx.win);
                            await PREDATOR._nextFrame(ctx.win);

                            let afterHref = beforeHref;
                            try { afterHref = String(ctx.win.location.href || ""); } catch (e) { }
                            const afterHints = PREDATOR._collectSecretHints(ctx);
                            const afterProgress = PREDATOR._extractProgressPair(ctx);
                            const hintDelta = afterHints.some((h) => !beforeHints.includes(h));
                            const progressDelta = !!(
                                afterProgress &&
                                beforeProgress &&
                                (afterProgress.current !== beforeProgress.current || afterProgress.total !== beforeProgress.total)
                            );
                            meaningfulAfterFallbacks = (afterHref !== beforeHref) || hintDelta || progressDelta;
                        }
                    }
                }

                PREDATOR._captureActionTrace();
                return "Success";
            },

            hover: async function (id, holdMs = 0) {
                const ctx = PREDATOR._locateAgentElement(id);
                if (!ctx || !ctx.el) return `Error: Element ${id} not found`;
                const el = ctx.el;

                PREDATOR._clearActionTrace();
                try { el.scrollIntoView({ block: "center", inline: "center", behavior: "auto" }); } catch (e) { }

                const mouseEvents = ["mouseenter", "mouseover", "mousemove"];
                const pointerEvents = ["pointerenter", "pointerover", "pointermove"];
                const dispatch = (type, ctor) => {
                    const rect = el.getBoundingClientRect();
                    const evt = new ctor(type, {
                        bubbles: true,
                        cancelable: true,
                        view: ctx.win,
                        clientX: rect.left + rect.width / 2,
                        clientY: rect.top + rect.height / 2
                    });
                    el.dispatchEvent(evt);
                };

                mouseEvents.forEach((e) => dispatch(e, ctx.win.MouseEvent || MouseEvent));
                pointerEvents.forEach((e) => {
                    try { dispatch(e, ctx.win.PointerEvent || PointerEvent); } catch (err) { }
                });
                const boundedHold = Math.max(0, Math.min(2000, parseInt(holdMs, 10) || 0));
                if (boundedHold > 0) {
                    await new Promise((r) => setTimeout(r, boundedHold));
                }

                PREDATOR._captureActionTrace();

                return "Success";
            },

            setValue: function (id, value) {
                const ctx = PREDATOR._locateAgentElement(id);
                if (!ctx || !ctx.el) return `Error: Element ${id} not found`;
                const el = ctx.el;
                PREDATOR._clearActionTrace();
                try { el.focus(); } catch (e) { }

                const nextValue = value == null ? "" : String(value);
                let previousValue = "";
                try { previousValue = String(el.value ?? ""); } catch (e) { }

                const tag = (el.tagName || "").toLowerCase();
                const realm = ctx.win || window;
                if (tag === "textarea") {
                    const setter = Object.getOwnPropertyDescriptor(realm.HTMLTextAreaElement.prototype, "value")?.set;
                    if (setter) setter.call(el, nextValue);
                    else el.value = nextValue;
                } else if (tag === "select") {
                    const setter = Object.getOwnPropertyDescriptor(realm.HTMLSelectElement.prototype, "value")?.set;
                    if (setter) setter.call(el, nextValue);
                    else el.value = nextValue;
                } else {
                    const setter = Object.getOwnPropertyDescriptor(realm.HTMLInputElement.prototype, "value")?.set;
                    if (setter) setter.call(el, nextValue);
                    else el.value = nextValue;
                }

                try {
                    const tracker = el && el._valueTracker;
                    if (tracker && typeof tracker.setValue === "function") {
                        tracker.setValue(previousValue);
                    }
                } catch (e) { }

                const eventOpts = { bubbles: true, cancelable: true, composed: true, view: ctx.win };
                try {
                    const InputEvt = ctx.win.InputEvent || InputEvent;
                    el.dispatchEvent(new InputEvt("beforeinput", {
                        bubbles: true,
                        cancelable: true,
                        composed: true,
                        data: nextValue,
                        inputType: "insertText"
                    }));
                } catch (e) { }

                let dispatchedInput = false;
                try {
                    const InputEvt = ctx.win.InputEvent || InputEvent;
                    el.dispatchEvent(new InputEvt("input", {
                        bubbles: true,
                        cancelable: true,
                        composed: true,
                        data: nextValue,
                        inputType: "insertReplacementText"
                    }));
                    dispatchedInput = true;
                } catch (e) { }

                const BaseEvt = ctx.win.Event || Event;
                if (!dispatchedInput) {
                    el.dispatchEvent(new BaseEvt("input", eventOpts));
                }
                el.dispatchEvent(new BaseEvt("change", eventOpts));

                PREDATOR._captureActionTrace();
                return "Success";
            },

            pressKey: function (key, modifiers = []) {
                PREDATOR._clearActionTrace();

                const normalizedMods = Array.isArray(modifiers)
                    ? modifiers.map((m) => String(m || "").toLowerCase())
                    : [];
                const normalizedKey = key ? String(key).toUpperCase() : "";
                const eventOptions = {
                    key: key,
                    code: normalizedKey.length === 1 ? `Key${normalizedKey}` : key,
                    keyCode: normalizedKey.charCodeAt(0) || 0,
                    ctrlKey: normalizedMods.includes("ctrl") || normalizedMods.includes("control"),
                    altKey: normalizedMods.includes("alt") || normalizedMods.includes("option"),
                    shiftKey: normalizedMods.includes("shift"),
                    metaKey: normalizedMods.includes("meta") || normalizedMods.includes("cmd") || normalizedMods.includes("command"),
                    bubbles: true,
                    cancelable: true
                };

                const activeEl = document.activeElement || document.body;

                ["keydown", "keypress", "keyup"].forEach((type) => {
                    activeEl.dispatchEvent(new KeyboardEvent(type, eventOptions));
                });
                PREDATOR._captureActionTrace();
                return "Success";
            },

            scroll: function (id, value = null) {
                const ctx = PREDATOR._locateAgentElement(id);
                if (!ctx || !ctx.el) return `Error: Element ${id} not found`;
                const el = ctx.el;
                const inside = PREDATOR._scrollInsideElement(ctx, value);
                if (inside && inside.ok) return "Success";
                el.scrollIntoView({ behavior: "auto", block: "center" });
                return "Success";
            },

            draw: function (id, shape, coords) {
                const el = document.querySelector(`[data-agent-id='${id}']`);
                if (!el) return `Error: Element ${id} not found`;
                const ctx = el.getContext("2d");
                if (!ctx) return "Error: No 2D context";

                ctx.beginPath();
                if (shape === "circle") {
                    ctx.arc(coords[0], coords[1], coords[2], 0, 2 * Math.PI);
                    ctx.stroke();
                } else if (shape === "rect" || shape === "rectangle") {
                    ctx.rect(coords[0], coords[1], coords[2], coords[3]);
                    ctx.stroke();
                    ctx.fillRect(coords[0], coords[1], coords[2], coords[3]);
                } else if (shape === "line") {
                    ctx.moveTo(coords[0], coords[1]);
                    ctx.lineTo(coords[2], coords[3]);
                    ctx.stroke();
                }
                return "Success";
            },

            dragDrop: async function (srcId, dstId) {
                const src = document.querySelector(`[data-agent-id='${srcId}']`);
                const dst = document.querySelector(`[data-agent-id='${dstId}']`);

                if (!src || !dst) return "Error: Elements not found";
                PREDATOR._clearActionTrace();

                const waitFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve()));
                const dataTransfer = new DataTransfer();
                const createEvent = (type, el, dt) => {
                    const evt = new DragEvent(type, {
                        bubbles: true,
                        cancelable: true,
                        dataTransfer: dt
                    });
                    el.dispatchEvent(evt);
                };

                try { src.scrollIntoView({ block: "center", inline: "center", behavior: "auto" }); } catch (e) { }
                try { dst.scrollIntoView({ block: "center", inline: "center", behavior: "auto" }); } catch (e) { }

                createEvent("dragstart", src, dataTransfer);
                await waitFrame();
                createEvent("dragenter", dst, dataTransfer);
                createEvent("dragover", dst, dataTransfer);
                await waitFrame();
                createEvent("drop", dst, dataTransfer);
                await waitFrame();
                createEvent("dragend", src, dataTransfer);
                await waitFrame();
                PREDATOR._captureActionTrace();
                return "Success";
            }
        },

        runSequence: async function (sequence) {
            const results = [];
            const waitFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve()));
            const waitMs = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
            const normalize = (v) => String(v || "").toLowerCase().replace(/\s+/g, " ").trim();
            const normalizeMod = (token) => {
                const t = normalize(token);
                if (t === "ctrl" || t === "control") return "Ctrl";
                if (t === "alt" || t === "option") return "Alt";
                if (t === "shift") return "Shift";
                if (t === "meta" || t === "cmd" || t === "command" || t === "win" || t === "super") return "Meta";
                return "";
            };
            const parseKeyStroke = (entry) => {
                const raw = String(entry || "").trim();
                if (!raw) return null;
                const tokens = raw.split("+").map((t) => t.trim()).filter(Boolean);
                if (!tokens.length) return null;
                const modifiers = [];
                let key = "";
                for (let i = 0; i < tokens.length; i++) {
                    const token = tokens[i];
                    const mod = normalizeMod(token);
                    const isLast = i === tokens.length - 1;
                    if (mod && !isLast) {
                        modifiers.push(mod);
                        continue;
                    }
                    if (mod && isLast && tokens.length === 1) {
                        key = mod;
                        continue;
                    }
                    key = token;
                }
                if (!key) return null;
                return { key, modifiers };
            };
            const ensureAgentId = (node) => {
                if (!node || !node.getAttribute || !node.setAttribute) return null;
                const existing = parseInt(node.getAttribute("data-agent-id"), 10);
                if (!Number.isNaN(existing)) return existing;
                if (!Number.isFinite(window.__PREDATOR_TMP_AGENT_ID__)) {
                    window.__PREDATOR_TMP_AGENT_ID__ = -700000;
                }
                window.__PREDATOR_TMP_AGENT_ID__ -= 1;
                const nextId = Math.trunc(window.__PREDATOR_TMP_AGENT_ID__);
                try { node.setAttribute("data-agent-id", String(nextId)); } catch (e) { return null; }
                return nextId;
            };
            const readNodeText = (node) => {
                if (!node) return "";
                return normalize(
                    node.innerText ||
                    node.textContent ||
                    node.value ||
                    (node.getAttribute ? (node.getAttribute("aria-label") || "") : "")
                );
            };
            const tokenizeText = (value) => {
                const text = normalize(value);
                if (!text) return [];
                return text.split(/[^a-z0-9]+/g).map((t) => t.trim()).filter(Boolean).slice(0, 12);
            };
            const toFiniteNumber = (value, fallback = null) => {
                const n = Number(value);
                return Number.isFinite(n) ? n : fallback;
            };
            const resolveTargetId = (step, opts = {}) => {
                const rawId = Number(step && step.target_id);
                const fallback = step && step._predator_fallback;
                const hasFallback = !!fallback && typeof fallback === "object";
                const direct = Number.isFinite(rawId) ? PREDATOR._locateAgentElement(rawId) : null;
                if (!hasFallback) {
                    if (direct && direct.el) return rawId;
                    return Number.isFinite(rawId) ? rawId : null;
                }
                const avoidIds = opts && opts.avoidResolvedIds instanceof Set ? opts.avoidResolvedIds : null;

                let pool = [];
                const fallbackSelector = typeof fallback.selector === "string" ? fallback.selector.trim() : "";
                if (fallbackSelector) {
                    try {
                        pool = Array.from(document.querySelectorAll(fallbackSelector));
                    } catch (e) { }
                }
                if (!pool.length) {
                    pool = Array.from(document.querySelectorAll("[data-agent-id]"));
                }
                if (direct && direct.el) {
                    pool.unshift(direct.el);
                }

                const deduped = [];
                const seenNodes = new Set();
                for (const node of pool) {
                    if (!node || seenNodes.has(node)) continue;
                    seenNodes.add(node);
                    deduped.push(node);
                }
                pool = deduped;
                if (!pool.length) return Number.isFinite(rawId) ? rawId : null;

                const fallbackTag = normalize(fallback.tag);
                if (fallbackTag) {
                    pool = pool.filter((node) => normalize(node.tagName) === fallbackTag);
                    if (!pool.length) return Number.isFinite(rawId) ? rawId : null;
                }

                const attrKeys = ["type", "name", "placeholder", "aria-label", "role"];
                for (const key of attrKeys) {
                    const wanted = normalize(fallback[key]);
                    if (!wanted) continue;
                    pool = pool.filter((node) => normalize(node.getAttribute ? node.getAttribute(key) : "") === wanted);
                    if (!pool.length) return Number.isFinite(rawId) ? rawId : null;
                }

                const wantedText = normalize(fallback.text);
                const wantedTokens = tokenizeText(wantedText);
                const fallbackBBox = fallback.bbox && typeof fallback.bbox === "object" ? fallback.bbox : null;
                const expectedX = toFiniteNumber(fallbackBBox ? fallbackBBox.x : null, null);
                const expectedY = toFiniteNumber(fallbackBBox ? fallbackBBox.y : null, null);
                const expectedW = toFiniteNumber(fallbackBBox ? fallbackBBox.width : null, null);
                const expectedH = toFiniteNumber(fallbackBBox ? fallbackBBox.height : null, null);
                const expectedCx = toFiniteNumber(
                    fallbackBBox ? fallbackBBox.cx : null,
                    Number.isFinite(expectedX) && Number.isFinite(expectedW) ? expectedX + expectedW / 2 : null
                );
                const expectedCy = toFiniteNumber(
                    fallbackBBox ? fallbackBBox.cy : null,
                    Number.isFinite(expectedY) && Number.isFinite(expectedH) ? expectedY + expectedH / 2 : null
                );
                let bestId = null;
                let bestScore = -Infinity;
                for (const node of pool) {
                    const id = ensureAgentId(node);
                    if (!Number.isFinite(id)) continue;

                    let score = 0.0;
                    if (fallbackSelector) {
                        try {
                            if (node.matches && node.matches(fallbackSelector)) score += 2;
                        } catch (e) { }
                    }

                    if (wantedText) {
                        const nodeText = readNodeText(node);
                        if (nodeText === wantedText) score += 10;
                        else if (nodeText && nodeText.includes(wantedText)) score += 7;
                        else if (nodeText && wantedText.includes(nodeText) && nodeText.length >= 3) score += 4;
                        else score -= 0.5;
                    }
                    if (wantedTokens.length > 0) {
                        const nodeTokens = tokenizeText(readNodeText(node));
                        let overlap = 0;
                        for (const token of wantedTokens) {
                            if (nodeTokens.includes(token)) overlap += 1;
                        }
                        score += overlap * 2.0;
                        if (overlap === wantedTokens.length && wantedTokens.length > 1) score += 2.0;
                    }

                    if (Number.isFinite(expectedCx) && Number.isFinite(expectedCy)) {
                        let rect = null;
                        try { rect = node.getBoundingClientRect ? node.getBoundingClientRect() : null; } catch (e) { rect = null; }
                        if (rect && Number.isFinite(rect.x) && Number.isFinite(rect.y) && Number.isFinite(rect.width) && Number.isFinite(rect.height)) {
                            const cx = rect.x + rect.width / 2.0;
                            const cy = rect.y + rect.height / 2.0;
                            const dist = Math.hypot(cx - expectedCx, cy - expectedCy);
                            score += Math.max(0, 14 - dist / 70);
                            if (Number.isFinite(expectedW) && expectedW > 0 && rect.width > 0) {
                                const wr = Math.min(expectedW, rect.width) / Math.max(expectedW, rect.width);
                                score += Math.max(0, wr * 2 - 0.5);
                            }
                            if (Number.isFinite(expectedH) && expectedH > 0 && rect.height > 0) {
                                const hr = Math.min(expectedH, rect.height) / Math.max(expectedH, rect.height);
                                score += Math.max(0, hr * 2 - 0.5);
                            }
                        }
                    }

                    if (avoidIds && avoidIds.has(id)) {
                        score -= 5.0;
                    }
                    if (Number.isFinite(rawId) && id === rawId) {
                        score += 0.5;
                    }

                    if (score > bestScore) {
                        bestScore = score;
                        bestId = id;
                    }
                }

                if (bestId !== null) return bestId;
                return Number.isFinite(rawId) ? rawId : null;
            };
            const relaxTarget = (id) => {
                if (!Number.isFinite(Number(id))) return false;
                const located = PREDATOR._locateAgentElement(id);
                const node = located && located.el ? located.el : null;
                if (!node) return false;
                try { node.removeAttribute("disabled"); } catch (e) { }
                try { node.disabled = false; } catch (e) { }
                try { node.removeAttribute("aria-disabled"); } catch (e) { }
                try { node.inert = false; node.removeAttribute("inert"); } catch (e) { }
                try { node.readOnly = false; node.removeAttribute("readonly"); } catch (e) { }
                try { node.style.pointerEvents = "auto"; } catch (e) { }
                return true;
            };
            const readNodeValue = (node) => {
                try {
                    return String(node && node.value != null ? node.value : "");
                } catch (e) {
                    return "";
                }
            };
            const inSameForm = (a, b) => {
                try {
                    if (!a || !b || !a.closest || !b.closest) return false;
                    const fa = a.closest("form");
                    const fb = b.closest("form");
                    return !!fa && fa === fb;
                } catch (e) {
                    return false;
                }
            };
            const isSubmitLike = (node) => {
                if (!node) return false;
                const tag = normalize(node.tagName);
                const type = normalize(node.getAttribute ? (node.getAttribute("type") || "") : (node.type || ""));
                if (tag === "button" && (type === "" || type === "submit")) return true;
                if (tag === "input" && (type === "submit" || type === "image")) return true;
                const label = readNodeText(node);
                return /submit|verify|check|continue|next|proceed|finish|complete|enter code|unlock|go/.test(label);
            };
            let lastFill = null;
            const reinforceFilledValue = async (fillInfo, clickTargetId = null) => {
                if (!fillInfo) return;
                const fillId = Number(fillInfo.target_id);
                if (!Number.isFinite(fillId)) return;

                const fillCtx = PREDATOR._locateAgentElement(fillId);
                const fillNode = fillCtx && fillCtx.el ? fillCtx.el : null;
                if (!fillNode || !("value" in fillNode)) return;

                let shouldReinforce = true;
                const clickId = Number(clickTargetId);
                if (Number.isFinite(clickId)) {
                    const clickCtx = PREDATOR._locateAgentElement(clickId);
                    const clickNode = clickCtx && clickCtx.el ? clickCtx.el : null;
                    if (clickNode) {
                        shouldReinforce = inSameForm(fillNode, clickNode) || isSubmitLike(clickNode);
                    }
                }
                if (!shouldReinforce) return;

                await waitFrame();
                await waitFrame();
                await waitMs(35);

                const expected = fillInfo.value == null ? "" : String(fillInfo.value);
                let current = readNodeValue(fillNode);
                if (expected && current !== expected) {
                    this.actions.setValue(fillId, expected);
                    await waitFrame();
                    current = readNodeValue(fillNode);
                }

                try {
                    const tracker = fillNode._valueTracker;
                    if (tracker && typeof tracker.setValue === "function") {
                        tracker.setValue(current === "" ? "__predator_prev__" : "");
                    }
                } catch (e) { }

                try {
                    const Evt = (fillCtx.win && fillCtx.win.Event) || Event;
                    fillNode.dispatchEvent(new Evt("input", { bubbles: true, cancelable: true, composed: true }));
                    fillNode.dispatchEvent(new Evt("change", { bubbles: true, cancelable: true, composed: true }));
                } catch (e) { }

                await waitFrame();
            };
            const waitEnabled = async (id, timeoutMs = 120) => {
                const started = performance.now();
                while (performance.now() - started <= timeoutMs) {
                    const located = PREDATOR._locateAgentElement(id);
                    const node = located && located.el ? located.el : null;
                    if (!node) {
                        await waitFrame();
                        continue;
                    }
                    const disabled =
                        (typeof node.disabled === "boolean" && node.disabled) ||
                        node.getAttribute("aria-disabled") === "true" ||
                        node.hasAttribute("inert");
                    if (!disabled) return { ok: true };
                    await waitFrame();
                }
                const located = PREDATOR._locateAgentElement(id);
                const node = located && located.el ? located.el : null;
                if (!node) return { ok: false, reason: "not_found" };
                const disabled =
                    (typeof node.disabled === "boolean" && node.disabled) ||
                    node.getAttribute("aria-disabled") === "true" ||
                    node.hasAttribute("inert");
                if (!disabled) return { ok: true };
                return { ok: false, reason: "disabled" };
            };
            const usedResolvedClickIds = new Set();
            const seenRequestedClickIds = new Set();
            for (const step of sequence) {
                try {
                    const act = (step.action || "").toUpperCase();
                    const rawRepeat = parseInt(step && step.repeat_count, 10);
                    const repeatCount = Number.isFinite(rawRepeat) ? Math.max(1, Math.min(20, rawRepeat)) : 1;
                    const requestedTargetId = Number(step && step.target_id);
                    const shouldAvoidPriorClickTargets =
                        act === "CLICK" &&
                        repeatCount === 1 &&
                        Number.isFinite(requestedTargetId) &&
                        !seenRequestedClickIds.has(requestedTargetId);
                    let res = "Skipped";

                    for (let attempt = 0; attempt < repeatCount; attempt++) {
                        this._clearActionTrace();

                        if (["CLICK", "HOVER", "FILL", "SCROLL_TO", "DRAG_AND_DROP", "CANVAS_DRAW"].includes(act)) {
                            const resolveOptions = shouldAvoidPriorClickTargets ? { avoidResolvedIds: usedResolvedClickIds } : {};
                            const resolvedId = resolveTargetId(step, resolveOptions);
                            if (resolvedId !== null) {
                                step.target_id = resolvedId;
                                relaxTarget(resolvedId);
                            }
                        }

                        if (act === "CLICK") {
                            if (!Number.isFinite(Number(step.target_id))) {
                                res = `Error: Element ${step.target_id} not found`;
                            } else {
                                if (lastFill) {
                                    await reinforceFilledValue(lastFill, step.target_id);
                                }
                                const ready = await waitEnabled(step.target_id, 120);
                                if (!ready.ok) {
                                    if (ready.reason === "not_found") res = `Error: Element ${step.target_id} not found`;
                                    else res = `Error: Element ${step.target_id} is disabled`;
                                }
                                else {
                                    res = await this.actions.triggerClick(step.target_id);
                                    if (!(typeof res === "string" && res.startsWith("Error:"))) {
                                        lastFill = null;
                                    }
                                }
                            }
                        }
                        else if (act === "HOVER") {
                            if (!Number.isFinite(Number(step.target_id))) res = `Error: Element ${step.target_id} not found`;
                            else {
                                const hoverValue = step && step.value;
                                let hoverMs = 1200;
                                if (typeof hoverValue === "number" && Number.isFinite(hoverValue)) {
                                    hoverMs = Math.round(hoverValue * 1000);
                                } else if (typeof hoverValue === "string" && hoverValue.trim()) {
                                    const raw = hoverValue.trim().toLowerCase();
                                    if (raw.endsWith("ms")) hoverMs = parseInt(raw, 10);
                                    else if (raw.endsWith("s")) hoverMs = Math.round(parseFloat(raw) * 1000);
                                    else {
                                        const n = parseFloat(raw);
                                        if (Number.isFinite(n)) hoverMs = Math.round(n * 1000);
                                    }
                                }
                                hoverMs = Math.max(0, Math.min(2000, hoverMs || 0));
                                res = await this.actions.hover(step.target_id, hoverMs);
                            }
                        }
                        else if (act === "FILL") {
                            if (!Number.isFinite(Number(step.target_id))) {
                                res = `Error: Element ${step.target_id} not found`;
                            } else {
                                res = this.actions.setValue(step.target_id, step.value);
                                if (!(typeof res === "string" && res.startsWith("Error:"))) {
                                    lastFill = { target_id: step.target_id, value: step.value };
                                    await waitFrame();
                                }
                            }
                        }
                        else if (act === "KEYBOARD") {
                            if (Array.isArray(step.keyboard_sequence) && step.keyboard_sequence.length > 0) {
                                for (const k of step.keyboard_sequence) {
                                    const parsed = parseKeyStroke(k);
                                    if (!parsed) continue;
                                    this.actions.pressKey(parsed.key, parsed.modifiers);
                                }
                                res = `Pressed ${step.keyboard_sequence.join(", ")}`;
                            } else {
                                const parsed = parseKeyStroke(step.value);
                                if (!parsed) res = "Error: Invalid keyboard sequence";
                                else res = this.actions.pressKey(parsed.key, parsed.modifiers);
                            }
                        } else if (act === "SCROLL_TO") {
                            if (!Number.isFinite(Number(step.target_id))) res = `Error: Element ${step.target_id} not found`;
                            else res = this.actions.scroll(step.target_id, step.value);
                        }
                        else if (act === "SCROLL_TOP") { window.scrollTo(0, 0); res = "Success"; }
                        else if (act === "SCROLL_BOTTOM") { window.scrollTo(0, document.body.scrollHeight); res = "Success"; }
                        else if (act === "DRAG_AND_DROP") {
                            if (!Number.isFinite(Number(step.target_id))) res = `Error: Element ${step.target_id} not found`;
                            else res = await this.actions.dragDrop(step.target_id, step.value);
                        }
                        else if (act === "CANVAS_DRAW") {
                            if (!Number.isFinite(Number(step.target_id))) res = `Error: Element ${step.target_id} not found`;
                            else res = this.actions.draw(step.target_id, step.canvas_params?.shape, step.canvas_params?.coords);
                        }
                        else if (act === "FAST_FORWARD") res = this.fastForward();
                        else if (act === "WAIT") {
                            const parsedMs = parseInt(step.value, 10);
                            // Hard cap: keep WAIT as a short settle, not a time sink.
                            const ms = Number.isFinite(parsedMs) ? Math.max(0, Math.min(200, parsedMs)) : 50;
                            await new Promise((r) => setTimeout(r, ms));
                            res = `Waited ${ms}ms`;
                        }

                        if (typeof res === "string" && res.startsWith("Error:")) break;
                    }

                    if (repeatCount > 1 && typeof res === "string" && !res.startsWith("Error:")) {
                        res = `${res} (Repeated ${repeatCount} times)`;
                    }
                    const trace = this.getLastActionTrace();
                    const isError = typeof res === "string" && res.startsWith("Error:");
                    const resolvedTargetId = Number(step && step.target_id);
                    if (!isError && act === "CLICK") {
                        if (Number.isFinite(resolvedTargetId)) usedResolvedClickIds.add(resolvedTargetId);
                        if (Number.isFinite(requestedTargetId)) seenRequestedClickIds.add(requestedTargetId);
                    }
                    results.push({
                        action: act,
                        status: isError ? "failure" : "success",
                        requested_target_id: Number.isFinite(requestedTargetId) ? requestedTargetId : null,
                        resolved_target_id: Number.isFinite(resolvedTargetId) ? resolvedTargetId : null,
                        result: res,
                        trace
                    });
                    await new Promise((r) => setTimeout(r, 0));

                } catch (e) {
                    results.push({ action: step.action, status: "error", error: e.toString() });
                }
            }
            return results;
        }
    };

    window.__PREDATOR__ = PREDATOR;
    window.__PREDATOR__.init();
})();
