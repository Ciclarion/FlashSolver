from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import AgentConfig
from .models import Candidate, Cluster, Observation, VisualHint


@dataclass
class BuildResult:
    observation: Observation


class ObservationBuilder:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.predator_path = Path(__file__).parent / "instincts" / "predator.js"

    async def build(
        self,
        runtime: Any,
        history: list[Any],
        peek_cluster_ids: list[int] | None = None,
    ) -> BuildResult:
        if not runtime.page:
            raise RuntimeError("Runtime page not initialized")

        script = """
        (async function() {
            if (window.__PREDATOR__ && typeof window.__PREDATOR__.fastForward === 'function') {
                window.__PREDATOR__.fastForward();
            }

            // Settle the DOM quickly without an unconditional sleep.
            await new Promise((r) => {
                try {
                    requestAnimationFrame(() => requestAnimationFrame(() => r()));
                } catch (e) {
                    setTimeout(r, 0);
                }
            });

            const targets = [];
            let idCounter = 1;

            const DECORATIVE_TAGS = new Set([
                'path', 'svg', 'g', 'use', 'defs', 'symbol', 'clippath'
            ]);
            const GENERIC_TAGS = new Set([
                'div', 'span', 'section', 'article', 'aside', 'header', 'footer', 'main', 'body', 'html'
            ]);
            const INTERACTIVE_ROLES = new Set([
                'button', 'link', 'menuitem', 'option', 'checkbox', 'radio',
                'textbox', 'combobox', 'searchbox', 'tab', 'switch', 'slider'
            ]);
            const INLINE_HANDLER_PROPS = [
                'onclick', 'ondblclick', 'onmousedown', 'onmouseup', 'oncontextmenu',
                'oninput', 'onbeforeinput', 'onchange', 'onsubmit',
                'onkeydown', 'onkeyup', 'onkeypress',
                'onmouseenter', 'onmouseover', 'onmouseleave', 'onmousemove',
                'ondragstart', 'ondragenter', 'ondragover', 'ondragleave', 'ondrop', 'ondragend'
            ];

            function isVisible(el) {
                if (!el) return false;
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }

            function hasDirectCapturedListeners(el) {
                if (!('__predator_listeners' in el) || !el.__predator_listeners) return false;
                const listeners = el.__predator_listeners;
                for (const eventName of Object.keys(listeners)) {
                    if ((listeners[eventName] || []).length > 0) return true;
                }
                return false;
            }

            function hasReactHandler(el) {
                try {
                    for (const key in el) {
                        if (!key.startsWith('__reactProps') && !key.startsWith('__reactEventHandlers') && !key.startsWith('__reactFiber')) continue;
                        const value = el[key];
                        if (!value) continue;

                        const props = key.startsWith('__reactFiber')
                            ? (value && value.memoizedProps ? value.memoizedProps : null)
                            : value;
                        if (!props || typeof props !== 'object') continue;

                        for (const propName of Object.keys(props)) {
                            if (/^on[A-Z]/.test(propName) && typeof props[propName] === 'function') {
                                return true;
                            }
                        }
                    }
                } catch (e) {}
                return false;
            }

            function isStrictlyInteractive(el) {
                if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
                const tag = el.tagName.toLowerCase();
                if (DECORATIVE_TAGS.has(tag)) return false;

                if (tag === 'button' || tag === 'a' || tag === 'input' || tag === 'textarea' ||
                    tag === 'select' || tag === 'details' || tag === 'option' || tag === 'summary') {
                    return true;
                }
                if (tag === 'canvas' || tag === 'video' || tag === 'audio') return true;
                if (el.isContentEditable) return true;

                const role = (el.getAttribute('role') || '').toLowerCase();
                if (role && INTERACTIVE_ROLES.has(role)) return true;

                const tabIndexAttr = el.getAttribute('tabindex');
                if (tabIndexAttr !== null && tabIndexAttr !== '-1') return true;

                if (el.draggable || el.getAttribute('draggable') === 'true') return true;
                if (el.getAttribute('droppable') === 'true') return true;

                for (const prop of INLINE_HANDLER_PROPS) {
                    try {
                        if (el[prop]) return true;
                    } catch (e) {}
                    if (el.hasAttribute && el.hasAttribute(prop)) return true;
                }

                if (hasDirectCapturedListeners(el)) return true;
                if (hasReactHandler(el)) return true;

                return false;
            }

            function hasMeaningfulPointerInteractivity(el, style, logic) {
                if (!style || style.cursor !== 'pointer') return false;
                const tag = (el.tagName || '').toLowerCase();
                if (DECORATIVE_TAGS.has(tag)) return false;

                const caps = logic && logic.capabilities ? logic.capabilities : {};
                const hasEvents = Array.isArray(caps.events) && caps.events.length > 0;
                const hasHandlers = Number(caps.handler_count || 0) > 0;
                const hasActions = Array.isArray(caps.actions) && caps.actions.length > 0;
                const hasTags = Array.isArray(logic.tags) && logic.tags.length > 0;

                if (hasEvents || hasHandlers || hasActions || hasTags) return true;

                const role = (el.getAttribute('role') || '').toLowerCase();
                if (INTERACTIVE_ROLES.has(role)) return true;
                if (el.tagName === 'BUTTON' || el.tagName === 'A') return true;
                return false;
            }

            function getAttributes(el) {
                const attrs = {};
                if (!el || !el.attributes) return attrs;

                for (let i = 0; i < el.attributes.length; i++) {
                    const a = el.attributes[i];
                    const name = a.name;
                    if (
                        name === 'id' || name === 'class' || name === 'name' || name === 'type' ||
                        name === 'placeholder' || name === 'value' || name === 'href' ||
                        name === 'role' || name === 'tabindex' || name === 'draggable' ||
                        name === 'contenteditable' || name === 'aria-label' || name === 'aria-disabled' ||
                        name.startsWith('aria-') || name.startsWith('data-')
                    ) {
                        attrs[name] = a.value;
                    }
                }
                return attrs;
            }

            function getCssPath(el) {
                if (!el || el.nodeType !== Node.ELEMENT_NODE) return '';
                if (el.id) return '#' + el.id;
                const tag = el.tagName.toLowerCase();
                const cls = typeof el.className === 'string' ? el.className.trim().split(/\\s+/).filter(Boolean).slice(0, 2).join('.') : '';
                return cls ? `${tag}.${cls}` : tag;
            }

            function traverse(node, depth) {
                if (depth > 24) return null;

                if (node.nodeType === Node.TEXT_NODE) {
                    const text = (node.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!text) return null;
                    return { type: 'text', content: text };
                }

                if (node.nodeType !== Node.ELEMENT_NODE) return null;
                if (!isVisible(node)) return null;

                const childNodes = [];
                let hasInteractiveDescendant = false;

                if (node.childNodes && node.childNodes.length > 0) {
                    node.childNodes.forEach(child => {
                        const res = traverse(child, depth + 1);
                        if (!res) return;
                        childNodes.push(res);
                        if (res.type === 'interactive' || res.containsInteractive) hasInteractiveDescendant = true;
                    });
                }

                const id = idCounter++;
                node.setAttribute('data-agent-id', id);

                let logic = { tags: [], code: '', capabilities: {} };
                if (window.__PREDATOR__ && typeof window.__PREDATOR__.analyze === 'function') {
                    logic = window.__PREDATOR__.analyze(node) || logic;
                }

                const style = window.getComputedStyle(node);
                const strictInteractive = isStrictlyInteractive(node);
                const hasCapabilities = logic && logic.capabilities && (
                    (Array.isArray(logic.capabilities.events) && logic.capabilities.events.length > 0) ||
                    (Number(logic.capabilities.handler_count || 0) > 0) ||
                    (Array.isArray(logic.capabilities.actions) && logic.capabilities.actions.length > 0)
                );
                const pointerInteractive = hasMeaningfulPointerInteractivity(node, style, logic);

                let isTarget = strictInteractive || hasCapabilities || pointerInteractive || (logic.tags && logic.tags.length > 0);

                const tag = node.tagName.toLowerCase();
                if (isTarget && DECORATIVE_TAGS.has(tag) && !hasCapabilities && !strictInteractive) {
                    isTarget = false;
                }

                if (isTarget && GENERIC_TAGS.has(tag) && hasInteractiveDescendant) {
                    const meaningfulTags = (logic.tags || []).filter(t => t !== '[INTERACTIVE]');
                    const actions = (logic.capabilities && logic.capabilities.actions) ? logic.capabilities.actions : [];
                    const hasSpecialAction = actions.includes('HOVER') || actions.includes('DRAG_AND_DROP') || actions.includes('KEYBOARD');
                    if (meaningfulTags.length === 0 && !hasSpecialAction) {
                        isTarget = false;
                    }
                }

                if (!isTarget) {
                    return {
                        type: 'container',
                        id: id,
                        tag: tag,
                        children: childNodes,
                        containsInteractive: hasInteractiveDescendant
                    };
                }

                const rect = node.getBoundingClientRect();
                const viewportW = window.innerWidth || document.documentElement.clientWidth || 0;
                const viewportH = window.innerHeight || document.documentElement.clientHeight || 0;
                const z = parseInt(style.zIndex, 10);
                const zIndex = Number.isNaN(z) ? 0 : z;

                let safeText = '';
                try {
                    safeText = (node.innerText || node.textContent || '').replace(/\\s+/g, ' ').trim();
                } catch (e) {}

                const offscreen = rect.bottom < 0 || rect.top > viewportH || rect.right < 0 || rect.left > viewportW;
                const attrs = getAttributes(node);
                const styleFlags = {
                    pointer: style.cursor === 'pointer',
                    disabled: node.disabled === true || attrs['aria-disabled'] === 'true',
                    readonly: node.readOnly === true,
                    contenteditable: node.isContentEditable === true
                };

                const cand = {
                    id: id,
                    tag: tag,
                    text: safeText,
                    role: attrs.role || '',
                    attrs: attrs,
                    bbox: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
                    visible: true,
                    offscreen: offscreen,
                    style_flags: styleFlags,
                    z_index: zIndex,
                    in_iframe: false,
                    logic_tags: logic.tags || [],
                    handler_code: logic.code || '',
                    interaction_capabilities: logic.capabilities || {},
                    selector: getCssPath(node),
                    metadata: {}
                };
                targets.push(cand);

                return {
                    type: 'interactive',
                    id: id,
                    tag: cand.tag,
                    text: cand.text,
                    tags: cand.logic_tags,
                    children: childNodes,
                    containsInteractive: true
                };
            }

            const tree = traverse(document.body, 0);
            let clusters = [];
            let active_timers = 0;
            if (window.__PREDATOR__) {
                clusters = window.__PREDATOR__.getClusters();
                active_timers = (window.__PREDATOR_TIMERS__ && window.__PREDATOR_TIMERS__.size) || 0;
            }

            return {
                meta: {
                    url: window.location.href,
                    title: document.title,
                    active_timers: active_timers,
                    dom_tree: tree
                },
                interactive_targets: targets,
                visual_hints: [],
                obstructions: [],
                clusters: clusters
            };
        })();
        """

        data = await runtime.page.evaluate(script)

        targets = [Candidate(**t) for t in data["interactive_targets"]]
        hints = [VisualHint(**h) for h in data["visual_hints"]]
        clusters = [Cluster(**c) for c in data["clusters"]]

        obs = Observation(
            meta=data["meta"],
            visual_hints=hints,
            obstructions=[],
            clusters=clusters,
            interactive_targets=targets,
        )

        return BuildResult(observation=obs)
