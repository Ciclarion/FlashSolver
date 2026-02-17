(function () {
    if (window.__PREDATOR_HOOK_INJECTED) return;
    window.__PREDATOR_HOOK_INJECTED = true;

    // Disable visual latency as early as possible.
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
        if (document.head) {
            document.head.appendChild(style);
        } else {
            document.addEventListener("DOMContentLoaded", () => {
                document.head.appendChild(style);
            });
        }
    } catch (e) { }

    const originalAdd = EventTarget.prototype.addEventListener;
    const originalRemove = EventTarget.prototype.removeEventListener;

    // Keep this non-enumerable to avoid breaking app loops over object keys.
    Object.defineProperty(EventTarget.prototype, "__predator_listeners", {
        value: null,
        writable: true,
        enumerable: false,
        configurable: true
    });

    const listenerRegistry = [];
    const targetWrapperMap = new WeakMap();
    const listenerObjectIds = new WeakMap();
    const eventTrace = [];
    const MAX_REGISTRY = 20000;
    const MAX_TRACE = 400;
    let listenerIdCounter = 1;
    let listenerObjectIdCounter = 1;

    function getListenerObjectId(listener, createIfMissing = true) {
        if (!listener || (typeof listener !== "function" && typeof listener !== "object")) {
            return null;
        }
        let id = listenerObjectIds.get(listener);
        if (!id && createIfMissing) {
            id = listenerObjectIdCounter++;
            listenerObjectIds.set(listener, id);
        }
        return id || null;
    }

    function normalizeOptions(options) {
        const normalized = { capture: false, once: false, passive: false };
        if (typeof options === "boolean") {
            normalized.capture = options;
            return normalized;
        }
        if (options && typeof options === "object") {
            normalized.capture = !!options.capture;
            normalized.once = !!options.once;
            normalized.passive = !!options.passive;
        }
        return normalized;
    }

    function safeCode(listener) {
        try {
            if (typeof listener === "function") return listener.toString();
            if (listener && typeof listener.handleEvent === "function") return listener.handleEvent.toString();
        } catch (e) { }
        return "";
    }

    function cleanCode(code) {
        if (!code) return "";
        return String(code).replace(/\s+/g, " ").trim();
    }

    function describeNode(node) {
        if (!node) return { kind: "none" };
        if (node === window) return { kind: "window" };
        if (node === document) return { kind: "document" };
        if (node.nodeType === Node.ELEMENT_NODE) {
            const el = node;
            return {
                kind: "element",
                tag: (el.tagName || "").toLowerCase(),
                id: el.id || "",
                className: typeof el.className === "string" ? el.className : "",
                role: el.getAttribute ? (el.getAttribute("role") || "") : "",
                agentId: el.getAttribute ? (el.getAttribute("data-agent-id") || "") : ""
            };
        }
        return { kind: "other" };
    }

    function ensureTargetStore(target, type) {
        if (!target.__predator_listeners) {
            Object.defineProperty(target, "__predator_listeners", {
                value: {},
                writable: true,
                enumerable: false,
                configurable: true
            });
        }
        if (!target.__predator_listeners[type]) {
            target.__predator_listeners[type] = [];
        }
    }

    function pushTrace(meta, event, currentTarget) {
        const pathAgentIds = [];
        try {
            if (event && typeof event.composedPath === "function") {
                const path = event.composedPath() || [];
                for (let i = 0; i < path.length; i++) {
                    const node = path[i];
                    if (node && node.nodeType === Node.ELEMENT_NODE && node.getAttribute) {
                        const id = node.getAttribute("data-agent-id");
                        if (id) {
                            const parsed = parseInt(id, 10);
                            if (!Number.isNaN(parsed)) pathAgentIds.push(parsed);
                        }
                    }
                    if (pathAgentIds.length >= 10) break;
                }
            }
        } catch (e) { }

        const delegated = meta.targetKind === "window" || meta.targetKind === "document" || meta.targetRef !== (event ? event.target : null);
        const entry = {
            ts: Date.now(),
            event_type: (event && event.type) || meta.type || "",
            listener_id: meta.id,
            delegated: delegated,
            target: describeNode(event ? event.target : null),
            current_target: describeNode(currentTarget),
            listener_target: meta.target,
            path_agent_ids: pathAgentIds,
            listener_source: meta.source
        };
        eventTrace.push(entry);
        if (eventTrace.length > MAX_TRACE) {
            eventTrace.splice(0, eventTrace.length - MAX_TRACE);
        }
    }

    function registerListener(target, type, source, options, wrapped, original) {
        const targetInfo = describeNode(target);
        const entry = {
            id: listenerIdCounter++,
            type: String(type || ""),
            source: cleanCode(source),
            options,
            targetKind: targetInfo.kind,
            target: targetInfo,
            targetRef: target,
            wrapped,
            original,
            timestamp: Date.now()
        };
        listenerRegistry.push(entry);
        if (listenerRegistry.length > MAX_REGISTRY) {
            listenerRegistry.splice(0, listenerRegistry.length - MAX_REGISTRY);
        }
        return entry;
    }

    EventTarget.prototype.addEventListener = function (type, listener, options) {
        if (!listener || !type) {
            return originalAdd.call(this, type, listener, options);
        }

        const normalizedOptions = normalizeOptions(options);
        const source = safeCode(listener);
        const listenerObjId = getListenerObjectId(listener);

        if (!targetWrapperMap.has(this)) targetWrapperMap.set(this, new Map());
        const wrapperMap = targetWrapperMap.get(this);
        const wrapperKey = `${String(type)}|${normalizedOptions.capture}|${listenerObjId}`;

        let wrapped = wrapperMap.get(wrapperKey);
        if (!wrapped) {
            wrapped = function (...args) {
                const event = args[0];
                const meta = wrapped.__predator_meta;
                if (meta) pushTrace(meta, event, this);

                if (typeof listener === "function") {
                    return listener.apply(this, args);
                }
                if (listener && typeof listener.handleEvent === "function") {
                    return listener.handleEvent.apply(listener, args);
                }
                return undefined;
            };
            wrapperMap.set(wrapperKey, wrapped);
        }

        const meta = registerListener(this, type, source, normalizedOptions, wrapped, listener);
        wrapped.__predator_meta = meta;

        ensureTargetStore(this, String(type));
        this.__predator_listeners[String(type)].push({
            id: meta.id,
            source: meta.source,
            listener: listener,
            wrapped: wrapped,
            options: normalizedOptions
        });

        return originalAdd.call(this, type, wrapped, options);
    };

    EventTarget.prototype.removeEventListener = function (type, listener, options) {
        if (!listener || !type) {
            return originalRemove.call(this, type, listener, options);
        }

        const normalizedOptions = normalizeOptions(options);
        const listenerObjId = getListenerObjectId(listener, false);
        const wrapperMap = targetWrapperMap.get(this);
        if (!wrapperMap || !listenerObjId) {
            return originalRemove.call(this, type, listener, options);
        }

        const wrapperKey = `${String(type)}|${normalizedOptions.capture}|${listenerObjId}`;
        const wrapped = wrapperMap.get(wrapperKey);
        if (!wrapped) {
            return originalRemove.call(this, type, listener, options);
        }

        wrapperMap.delete(wrapperKey);
        return originalRemove.call(this, type, wrapped, options);
    };

    window.__PREDATOR_LISTENER_REGISTRY_INTERNAL__ = listenerRegistry;
    window.__PREDATOR_GET_LISTENER_REGISTRY__ = () =>
        listenerRegistry.map((entry) => ({
            id: entry.id,
            type: entry.type,
            source: entry.source,
            options: entry.options,
            targetKind: entry.targetKind,
            target: entry.target,
            timestamp: entry.timestamp
        }));
    window.__PREDATOR_EVENT_TRACE__ = eventTrace;
    window.__PREDATOR_GET_EVENT_TRACE__ = (limit = 80) => {
        const n = Math.max(1, Math.min(500, Number(limit) || 80));
        return eventTrace.slice(-n);
    };
    window.__PREDATOR_CLEAR_EVENT_TRACE__ = () => {
        eventTrace.length = 0;
    };

    // --- TIME WARP ---
    let virtualTimeOffset = 0;

    window.__PREDATOR_ADVANCE_TIME__ = (ms) => {
        virtualTimeOffset += ms;
    };

    const originalDate = window.Date;
    const originalNow = Date.now;
    const originalPerformance = window.performance;
    const originalPerfNow = window.performance ? window.performance.now.bind(window.performance) : null;
    const originalSetInterval = window.setInterval;
    const originalClearTimeout = window.clearTimeout;
    const originalClearInterval = window.clearInterval;

    function FakeDate(...args) {
        if (!(this instanceof FakeDate)) {
            return new originalDate(originalNow() + virtualTimeOffset).toString();
        }
        if (args.length === 0) {
            return new originalDate(originalNow() + virtualTimeOffset);
        }
        return new originalDate(...args);
    }

    Object.getOwnPropertyNames(originalDate).forEach((prop) => {
        try {
            FakeDate[prop] = originalDate[prop];
        } catch (e) { }
    });

    FakeDate.now = function () {
        return originalNow() + virtualTimeOffset;
    };

    FakeDate.prototype = originalDate.prototype;
    FakeDate.prototype.constructor = FakeDate;
    window.Date = FakeDate;

    if (originalPerformance && originalPerfNow) {
        const proxyPerf = new Proxy(originalPerformance, {
            get(target, prop) {
                if (prop === "now") return () => originalPerfNow() + virtualTimeOffset;
                return Reflect.get(target, prop);
            }
        });
        try {
            Object.defineProperty(window, "performance", {
                value: proxyPerf,
                writable: true,
                configurable: true
            });
        } catch (e) {
            try {
                window.performance.now = () => originalPerfNow() + virtualTimeOffset;
            } catch (e2) { }
        }
    }

    window.requestAnimationFrame = function (callback) {
        const timestamp = (originalPerfNow ? originalPerfNow() : Date.now()) + virtualTimeOffset;
        try {
            callback(timestamp);
        } catch (e) { }
        return -1;
    };

    window.cancelAnimationFrame = function (id) { };

    let timerIdCounter = 1;
    window.__PREDATOR_TIMERS__ = new Map();
    const activeTimers = window.__PREDATOR_TIMERS__;

    window.setTimeout = function (callback, delay, ...args) {
        const d = delay || 0;
        virtualTimeOffset += d;
        const timerId = timerIdCounter++;

        try {
            if (typeof callback === "function") callback(...args);
            else eval(callback);
        } catch (e) { }

        activeTimers.set(timerId, {
            type: "timeout",
            id: timerId,
            callback,
            args,
            delay,
            timestamp: Date.now()
        });
        return timerId;
    };

    window.setInterval = function (callback, delay, ...args) {
        const d = delay || 0;
        virtualTimeOffset += d;
        const timerId = timerIdCounter++;

        try {
            if (typeof callback === "function") callback(...args);
            else eval(callback);
        } catch (e) { }

        const realId = originalSetInterval(() => {
            virtualTimeOffset += d;
            try {
                if (typeof callback === "function") callback(...args);
                else eval(callback);
            } catch (e) { }
        }, 1);

        activeTimers.set(timerId, {
            type: "interval",
            realId,
            id: timerId,
            callback,
            args,
            delay
        });
        return timerId;
    };

    window.clearTimeout = function (id) {
        if (activeTimers.has(id)) {
            const timer = activeTimers.get(id);
            if (timer.type === "timeout") originalClearTimeout(timer.realId);
            activeTimers.delete(id);
        }
        originalClearTimeout(id);
    };

    window.clearInterval = function (id) {
        if (activeTimers.has(id)) {
            const timer = activeTimers.get(id);
            if (timer.type === "interval") originalClearInterval(timer.realId);
            activeTimers.delete(id);
        }
        originalClearInterval(id);
    };

    // --- FAST MEDIA MODE ---
    // Keep media/speech side effects, but complete them quickly to avoid LLM loops on "playing..." UI states.
    try {
        if (!window.__PREDATOR_DISABLE_FAST_MEDIA__) {
            const FAST_MEDIA_RATE = 16;
            const FAST_SPEECH_RATE = 10;

            const speedUpMediaElement = (el) => {
                if (!el) return;
                try {
                    const nextRate = Math.max(Number(el.playbackRate) || 1, FAST_MEDIA_RATE);
                    el.defaultPlaybackRate = nextRate;
                    el.playbackRate = nextRate;
                } catch (e) { }
            };

            window.__PREDATOR_ACCELERATE_MEDIA__ = () => {
                try {
                    const media = document.querySelectorAll("audio,video");
                    media.forEach((el) => speedUpMediaElement(el));
                    return media.length;
                } catch (e) {
                    return 0;
                }
            };

            if (window.HTMLMediaElement && window.HTMLMediaElement.prototype) {
                const mediaProto = window.HTMLMediaElement.prototype;
                const originalPlay = mediaProto.play;
                if (typeof originalPlay === "function") {
                    mediaProto.play = function (...args) {
                        speedUpMediaElement(this);
                        return originalPlay.apply(this, args);
                    };
                }
            }

            if (window.speechSynthesis && typeof window.speechSynthesis.speak === "function") {
                const originalSpeak = window.speechSynthesis.speak.bind(window.speechSynthesis);
                const endedUtterances = new WeakSet();

                const forceUtteranceEnd = (utterance) => {
                    if (!utterance || endedUtterances.has(utterance)) return;
                    endedUtterances.add(utterance);

                    try {
                        utterance.dispatchEvent(new Event("end"));
                    } catch (e) { }

                    try {
                        if (typeof utterance.onend === "function") {
                            utterance.onend({
                                type: "end",
                                elapsedTime: 0,
                                charIndex: typeof utterance.text === "string" ? utterance.text.length : 0,
                                name: "__predator_fast_end__",
                                utterance
                            });
                        }
                    } catch (e) { }
                };

                window.speechSynthesis.speak = function (utterance) {
                    if (!utterance) return originalSpeak(utterance);

                    try {
                        const rate = Number(utterance.rate);
                        if (!Number.isNaN(rate)) utterance.rate = Math.max(rate, FAST_SPEECH_RATE);
                    } catch (e) { }

                    try {
                        if (typeof utterance.addEventListener === "function") {
                            utterance.addEventListener("end", () => forceUtteranceEnd(utterance), { once: true });
                        }
                    } catch (e) { }

                    const completeSoon = () => {
                        try {
                            Promise.resolve().then(() => forceUtteranceEnd(utterance));
                        } catch (e) {
                            forceUtteranceEnd(utterance);
                        }
                    };

                    try {
                        const out = originalSpeak(utterance);
                        completeSoon();
                        return out;
                    } catch (e) {
                        completeSoon();
                        throw e;
                    }
                };
            }

            try { window.__PREDATOR_ACCELERATE_MEDIA__(); } catch (e) { }
        }
    } catch (e) { }

    // --- FORCE REVEAL HIDDEN ELEMENTS (SAFE SCOPE) ---
    // Do not mutate head/title/meta/script/style/etc; only reveal likely interactive content in body.
    const NON_VISUAL_TAGS = new Set(["html", "head", "title", "meta", "script", "style", "link", "noscript", "template"]);
    const INTERACTIVE_TAGS = new Set(["button", "a", "input", "textarea", "select", "option", "summary", "details", "canvas", "video", "audio", "dialog"]);
    const INTERACTIVE_ROLES = new Set(["button", "link", "menuitem", "option", "checkbox", "radio", "textbox", "combobox", "searchbox", "tab", "switch", "slider", "dialog"]);
    const INTERACTIVE_ATTRS = [
        "onclick", "ondblclick", "onmousedown", "onmouseup", "oncontextmenu",
        "oninput", "onbeforeinput", "onchange", "onsubmit",
        "onkeydown", "onkeyup", "onkeypress",
        "onmouseenter", "onmouseover", "onmouseleave", "onmousemove",
        "ondragstart", "ondragenter", "ondragover", "ondragleave", "ondrop", "ondragend"
    ];

    function isPotentiallyInteractive(el) {
        if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
        const tag = (el.tagName || "").toLowerCase();
        if (NON_VISUAL_TAGS.has(tag)) return false;
        if (INTERACTIVE_TAGS.has(tag)) return true;
        if (el.isContentEditable) return true;
        if (el.draggable || el.getAttribute("draggable") === "true") return true;
        if (el.getAttribute("droppable") === "true") return true;

        const role = (el.getAttribute("role") || "").toLowerCase();
        if (role && INTERACTIVE_ROLES.has(role)) return true;

        const tabIndexAttr = el.getAttribute("tabindex");
        if (tabIndexAttr !== null && tabIndexAttr !== "-1") return true;

        for (const attr of INTERACTIVE_ATTRS) {
            if (el.hasAttribute && el.hasAttribute(attr)) return true;
            try {
                if (el[attr]) return true;
            } catch (e) { }
        }
        return false;
    }

    function revealElementIfNeeded(el) {
        if (!el || el.nodeType !== Node.ELEMENT_NODE) return;
        if (!document.body || !document.body.contains(el)) return;
        if (!isPotentiallyInteractive(el)) return;

        const style = window.getComputedStyle(el);
        if (style.display === "none") el.style.setProperty("display", "block", "important");
        if (parseFloat(style.opacity) < 0.1) el.style.setProperty("opacity", "1", "important");
        if (style.visibility === "hidden" || style.visibility === "collapse") {
            el.style.setProperty("visibility", "visible", "important");
        }
    }

    function forceRevealHiddenElements() {
        if (!document.body) return;
        revealElementIfNeeded(document.body);
        const allElements = document.body.querySelectorAll("*");
        allElements.forEach((el) => revealElementIfNeeded(el));
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", forceRevealHiddenElements);
    } else {
        forceRevealHiddenElements();
    }

    const revealObserver = new MutationObserver((mutations) => {
        mutations.forEach((mutation) => {
            mutation.addedNodes.forEach((node) => {
                if (node.nodeType !== Node.ELEMENT_NODE) return;
                revealElementIfNeeded(node);

                const children = node.querySelectorAll("*");
                children.forEach((child) => {
                    revealElementIfNeeded(child);
                });
            });
        });
    });

    if (document.body) {
        revealObserver.observe(document.body, { childList: true, subtree: true });
    } else {
        document.addEventListener("DOMContentLoaded", () => {
            revealObserver.observe(document.body, { childList: true, subtree: true });
        });
    }

    // --- SPA ROUTE SANITIZER (NO HARD RELOAD) ---
    // On in-app route changes:
    // 1) apply a soft DOM/form reset
    // 2) try a framework-level reset for React route boundaries (without injecting challenge answers)
    try {
        const safeKeys = (obj) => {
            try {
                return Object.keys(obj || {});
            } catch (e) {
                return [];
            }
        };

        const shouldSanitizeBetween = (fromHref, toHref) => {
            if (window.__PREDATOR_DISABLE_SPA_SOFT_RESET__) return false;
            let fromUrl;
            let toUrl;
            try {
                fromUrl = new URL(fromHref || location.href, location.href);
                toUrl = new URL(toHref || location.href, location.href);
            } catch (e) {
                return false;
            }

            // Keep same-origin only.
            if (toUrl.origin !== fromUrl.origin) return false;

            const changed =
                toUrl.pathname !== fromUrl.pathname ||
                toUrl.search !== fromUrl.search;
            if (!changed) return false;
            return true;
        };

        const clearControlValue = (el) => {
            const tag = (el.tagName || "").toLowerCase();
            const type = String(el.type || "").toLowerCase();

            if (tag === "select") {
                try { el.selectedIndex = -1; } catch (e) { }
                return;
            }
            if (type === "checkbox" || type === "radio") {
                try { el.checked = false; } catch (e) { }
                return;
            }
            if (tag === "input" || tag === "textarea") {
                try {
                    const proto = tag === "textarea" ? window.HTMLTextAreaElement?.prototype : window.HTMLInputElement?.prototype;
                    const setter = proto && Object.getOwnPropertyDescriptor(proto, "value")?.set;
                    if (setter) setter.call(el, "");
                    else el.value = "";
                } catch (e) {
                    try { el.value = ""; } catch (e2) { }
                }
            }
        };

        const dispatchControlEvents = (el) => {
            try { el.dispatchEvent(new Event("input", { bubbles: true, cancelable: true })); } catch (e) { }
            try { el.dispatchEvent(new Event("change", { bubbles: true, cancelable: true })); } catch (e) { }
            try { el.dispatchEvent(new Event("blur", { bubbles: true })); } catch (e) { }
        };

        const softResetRouteState = () => {
            try {
                const forms = document.querySelectorAll("form");
                forms.forEach((form) => {
                    try { form.reset(); } catch (e) { }
                });

                const controls = document.querySelectorAll("input, textarea, select");
                controls.forEach((el) => {
                    clearControlValue(el);
                    dispatchControlEvents(el);
                });
            } catch (e) { }

            // Give site code a generic hook to react to route-reset without a full page reload.
            try {
                window.dispatchEvent(new CustomEvent("__PREDATOR_ROUTE_SOFT_RESET__", {
                    detail: { href: location.href, ts: Date.now() }
                }));
            } catch (e) { }
        };
        window.__PREDATOR_FORCE_ROUTE_SOFT_RESET__ = () => {
            try { softResetRouteState(); } catch (e) { }
            return "ok";
        };

        const toHostRootFiber = (fiber) => {
            let cursor = fiber;
            let guard = 0;
            while (cursor && guard < 400) {
                if (cursor.tag === 3) return cursor;
                cursor = cursor.return;
                guard++;
            }
            return null;
        };

        const findFiberOnNode = (node) => {
            if (!node || typeof node !== "object") return null;
            const keys = safeKeys(node);
            for (let i = 0; i < keys.length; i++) {
                const key = keys[i];
                if (!key) continue;
                if (!key.startsWith("__reactContainer") && !key.startsWith("__reactFiber")) continue;
                const fiber = node[key];
                if (fiber && typeof fiber === "object") return fiber;
            }
            try {
                const rootContainer = node._reactRootContainer;
                const internalRoot = rootContainer && rootContainer._internalRoot;
                if (internalRoot && internalRoot.current) return internalRoot.current;
            } catch (e) { }
            return null;
        };

        const collectReactHostRoots = () => {
            const roots = new Set();
            const addNodeRoot = (node) => {
                const hostRoot = toHostRootFiber(findFiberOnNode(node));
                if (hostRoot) roots.add(hostRoot);
            };
            addNodeRoot(document.documentElement);
            addNodeRoot(document.body);

            const rootNode = document.body || document.documentElement;
            if (!rootNode) return Array.from(roots);

            const walker = document.createTreeWalker(rootNode, NodeFilter.SHOW_ELEMENT);
            let node = walker.currentNode;
            let scanned = 0;
            while (node && scanned < 2500) {
                addNodeRoot(node);
                if (roots.size >= 4) break;
                node = walker.nextNode();
                scanned++;
            }
            return Array.from(roots);
        };

        const fiberTypeName = (fiber) => {
            if (!fiber) return "";
            const type = fiber.type || fiber.elementType || null;
            if (!type) return "";
            if (typeof type === "string") return type;
            if (typeof type === "function") return type.displayName || type.name || "";
            if (typeof type === "object") {
                if (type.displayName) return String(type.displayName);
                if (type.name) return String(type.name);
                if (type.render && type.render.name) return String(type.render.name);
            }
            return "";
        };

        const scoreRouteBoundaryFiber = (fiber, pathHint) => {
            if (!fiber || typeof fiber !== "object") return -999;
            if (fiber.tag === 3 || fiber.tag === 5 || fiber.tag === 6) return -999;

            let score = 0;
            const name = fiberTypeName(fiber).toLowerCase();
            if (name) {
                if (name.includes("provider") || name.includes("context")) score -= 2;
                if (/route|router|outlet|page|screen|step|puzzle|challenge/.test(name)) score += 4;
            }

            const props =
                (fiber.memoizedProps && typeof fiber.memoizedProps === "object")
                    ? fiber.memoizedProps
                    : ((fiber.pendingProps && typeof fiber.pendingProps === "object") ? fiber.pendingProps : null);
            if (props) {
                const keys = safeKeys(props);
                for (let i = 0; i < keys.length; i++) {
                    const key = String(keys[i] || "");
                    const lowered = key.toLowerCase();
                    if (!lowered) continue;
                    if (
                        lowered.includes("location") ||
                        lowered.includes("pathname") ||
                        lowered.includes("params") ||
                        lowered.includes("route") ||
                        lowered.includes("router") ||
                        lowered.includes("match") ||
                        lowered.includes("step") ||
                        lowered.includes("puzzle")
                    ) {
                        score += 3;
                    }

                    const value = props[key];
                    if (typeof value === "string" && pathHint && value.length <= 280) {
                        if (value === pathHint || value.includes(pathHint) || pathHint.includes(value)) score += 2;
                    } else if (value && typeof value === "object") {
                        try {
                            if (typeof value.pathname === "string" && value.pathname === location.pathname) score += 4;
                        } catch (e) { }
                    }
                }
            }

            if (fiber.memoizedState) score += 1;
            if (fiber.updateQueue) score += 1;
            if (fiber.child) score += 1;
            return score;
        };

        const pickRouteBoundaryFiber = (hostRootFiber, pathHint) => {
            if (!hostRootFiber || !hostRootFiber.child) return null;

            const stack = [hostRootFiber.child];
            let best = null;
            let bestScore = -999;
            let seen = 0;

            while (stack.length && seen < 3500) {
                const fiber = stack.pop();
                seen++;
                if (!fiber || typeof fiber !== "object") continue;

                const score = scoreRouteBoundaryFiber(fiber, pathHint);
                if (score > bestScore) {
                    bestScore = score;
                    best = fiber;
                }

                if (fiber.sibling) stack.push(fiber.sibling);
                if (fiber.child) stack.push(fiber.child);
            }

            if (best && bestScore >= 3) return best;

            const fallbackStack = [hostRootFiber.child];
            seen = 0;
            while (fallbackStack.length && seen < 2000) {
                const fiber = fallbackStack.pop();
                seen++;
                if (!fiber || typeof fiber !== "object") continue;
                if (fiber.tag !== 5 && fiber.tag !== 6 && (fiber.memoizedState || fiber.updateQueue)) return fiber;
                if (fiber.sibling) fallbackStack.push(fiber.sibling);
                if (fiber.child) fallbackStack.push(fiber.child);
            }
            return hostRootFiber.child;
        };

        const clearPendingQueue = (queueLike) => {
            if (!queueLike || typeof queueLike !== "object") return;
            try { if ("pending" in queueLike) queueLike.pending = null; } catch (e) { }
            try { if ("interleaved" in queueLike) queueLike.interleaved = null; } catch (e) { }
            try { if ("lanes" in queueLike) queueLike.lanes = 0; } catch (e) { }
        };

        const markFiberForRemount = (fiber, marker) => {
            if (!fiber || typeof fiber !== "object") return false;
            let patched = false;

            const patchOne = (node) => {
                if (!node || typeof node !== "object") return;

                try {
                    node.key = marker;
                    patched = true;
                } catch (e) { }

                try { clearPendingQueue(node.updateQueue); } catch (e) { }
                try { clearPendingQueue(node.updateQueue && node.updateQueue.shared); } catch (e) { }

                try {
                    let hook = node.memoizedState;
                    let guard = 0;
                    while (hook && guard < 120) {
                        if (hook.queue) clearPendingQueue(hook.queue);
                        hook = hook.next;
                        guard++;
                    }
                } catch (e) { }
            };

            patchOne(fiber);
            patchOne(fiber.alternate);
            return patched;
        };

        const triggerReactRouterRefresh = (marker) => {
            let nextState = {};
            if (history.state && typeof history.state === "object") {
                try { nextState = Object.assign({}, history.state); } catch (e) { }
            }
            nextState.__predator_route_reset_epoch = marker;

            try { history.replaceState(nextState, document.title, location.href); } catch (e) { }

            try {
                window.dispatchEvent(new PopStateEvent("popstate", { state: nextState }));
            } catch (e) {
                try { window.dispatchEvent(new Event("popstate")); } catch (e2) { }
            }

            try {
                window.dispatchEvent(new CustomEvent("__PREDATOR_ROUTE_FRAMEWORK_RESET__", {
                    detail: { href: location.href, marker, ts: Date.now() }
                }));
            } catch (e) { }
        };

        let reactRemountEpoch = 0;
        let reactRemountInFlight = false;

        const reactRouteRemount = () => {
            if (window.__PREDATOR_DISABLE_FRAMEWORK_ROUTE_RESET__) return { status: "disabled_framework" };
            if (window.__PREDATOR_DISABLE_REACT_ROUTE_REMOUNT__) return { status: "disabled_react" };
            if (reactRemountInFlight) return { status: "in_flight" };

            reactRemountInFlight = true;
            const marker = `__predator_route_${Date.now()}_${++reactRemountEpoch}`;
            let rootsCount = 0;
            let remounted = 0;

            try {
                const roots = collectReactHostRoots();
                rootsCount = roots.length;
                if (rootsCount > 0) {
                    const pathHint = `${location.pathname || ""}${location.search || ""}`;
                    for (let i = 0; i < roots.length; i++) {
                        const rootFiber = roots[i];
                        const boundary = pickRouteBoundaryFiber(rootFiber, pathHint);
                        if (!boundary) continue;
                        if (markFiberForRemount(boundary, marker)) remounted++;
                    }
                    if (remounted > 0) triggerReactRouterRefresh(marker);
                }
            } catch (e) { }
            setTimeout(() => { reactRemountInFlight = false; }, 250);
            return {
                status: remounted > 0 ? "patched" : "noop",
                roots: rootsCount,
                remounted: remounted
            };
        };

        window.__PREDATOR_FORCE_REACT_ROUTE_REMOUNT__ = reactRouteRemount;

        const maybeSoftResetForSpaNav = (fromHref, toHref) => {
            if (!shouldSanitizeBetween(fromHref, toHref)) return;
            const run = () => {
                try { softResetRouteState(); } catch (e) { }
                try { reactRouteRemount(); } catch (e) { }
            };
            const rawDelay = Number(window.__PREDATOR_ROUTE_RESET_DELAY_MS__);
            const delayMs = Number.isFinite(rawDelay) ? Math.max(0, Math.min(2000, rawDelay)) : 120;
            try { requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(run, delayMs))); } catch (e) { setTimeout(run, delayMs); }
        };

        let lastObservedHref = location.href;

        const originalPushState = history.pushState;
        history.pushState = function (...args) {
            const before = location.href;
            const out = originalPushState.apply(this, args);
            const after = location.href;
            if (before !== after) maybeSoftResetForSpaNav(before, after);
            lastObservedHref = after;
            return out;
        };

        const originalReplaceState = history.replaceState;
        history.replaceState = function (...args) {
            const before = location.href;
            const out = originalReplaceState.apply(this, args);
            const after = location.href;
            if (before !== after) maybeSoftResetForSpaNav(before, after);
            lastObservedHref = after;
            return out;
        };

        window.addEventListener("popstate", () => {
            const current = location.href;
            maybeSoftResetForSpaNav(lastObservedHref, current);
            lastObservedHref = current;
        });
    } catch (e) { }
})();
