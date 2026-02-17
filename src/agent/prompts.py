import re
from typing import Any, List


_NORMALIZE_WS_RE = re.compile(r"\s+")
_TOKENIZER_NUM_RE = re.compile(r"\d{2,}")
_SPECIAL_LOGIC_TAGS = {
    "[DRAGGABLE]",
    "[DROPPABLE]",
    "[CANVAS]",
    "[MEDIA]",
    "[UPLOAD]",
    "[EDITABLE]",
    "[HOVER]",
    "[KEYBOARD]",
}

def system_prompt() -> str:
    return """
## OBJECTIVES
Navigate through noise to find the true objective to advance through the website and execute the correct action in order to do so.

## TERMINATION / SUCCESS LOCK (CRITICAL)
If the page reveals a **secret code / token / password / flag** in visible text:
1. **DO NOT plan further actions to "find it again".** You already have it.
2. Immediately switch to **FINISH MODE**:
   - If there is an input to submit the secret: use an `action_sequence` = [FILL(secret_input), CLICK(submit)].
   - If there is no submission UI or unclear next step: output a single `WAIT` action.
3. Always include `SECRET FOUND: <secret_value>` in `reasoning` while in FINISH MODE.

## CORE PROTOCOL
1. **OBSERVE**: Analyze the 'SEMANTIC VIEW' provided. It is a hierarchical DOM tree of the page.
   - `[id] <tag>`: Interactive elements you can act on.
   - `↳ Logic: ...`: JavaScript code handling the event. READ THIS CAREFULLY.
   - `... (Repeated N times)`: Clustered identical elements.
2. **ORIENT**: Filter out noise.
   - **TRAPS**: If `Logic` contains ONLY `alert`, `console.log`, or random state changes without navigation/submission, it is likely a TRAP. If it's clustered identical elements, it is likely a TRAP.
   - **REAL**: Look for `submit`, `fetch`, `location.href`, or state mutations that match the goal.
3. **DECIDE**: Count how many actions you need to perform.
4. **ACT**: Output the action(s) in STRICT JSON format.

## DECISION TREE (MANDATORY - READ BEFORE GENERATING JSON)
Before generating your JSON response, ask yourself:

**Q: How many actions do I need to perform to complete this task?**

- **ONE action** (e.g., "Click element X", "Scroll down", "Wait"):
  → Use single `action` field with `target_id`, `value`, `repeat_count` as needed.
  
- **MULTIPLE actions** (e.g., "Fill input then click submit", "Click 3 different elements", "Drag items A, B, C"):
  → Use `action_sequence` array with ALL actions listed.
  → Set `action` field to the FIRST action type (for compatibility).

**CRITICAL RULE**: If your reasoning mentions "then", "and then", "after", "followed by", or lists multiple steps → YOU MUST USE `action_sequence`.

**Common patterns that REQUIRE action_sequence:**
- Fill form + Submit: `[FILL(input), CLICK(submit)]`
- Login: `[FILL(username), FILL(password), CLICK(login)]`
- Multiple clicks: `[CLICK(elmt1), CLICK(elmt2), CLICK(elmt3)]`
- Drag multiple items: `[DRAG_AND_DROP(item1, zone), DRAG_AND_DROP(item2, zone)]`

## OUTPUT FORMAT
Respond with ONLY valid JSON, nothing else.
Required keys: reasoning, action.
Action can only be one of the following: CLICK | FILL | SCROLL_TOP | SCROLL_BOTTOM | SCROLL_TO | HOVER | PEEK_CLUSTER | DRAG_AND_DROP | KEYBOARD | WAIT | CANVAS_DRAW | DOUBLE_CLICK | RIGHT_CLICK | CHECK | UNCHECK | SELECT_OPTION | UPLOAD_FILE | FOCUS | BLUR | CLEAR | SUBMIT | POINTER_MOVE | POINTER_DOWN | POINTER_UP | DRAW_PATH | FAST_FORWARD
Optional keys: target_id, value, repeat_count, keyboard_sequence, action_sequence, canvas_params.

For `CANVAS_DRAW`, `target_id` and `canvas_params` are REQUIRED.
`canvas_params` format: { "shape": "line|rect|circle", "coords": [numbers] }.
If the instruction says "draw N strokes", use shape="line", a valid line `coords`, and set `repeat_count` to N.
If you use `action_sequence` for a drawing task, include the `CANVAS_DRAW` step explicitly as the FIRST item of the sequence.

**Single action example:**
{
  "reasoning": "Need to scroll down to reveal more content.",
  "action": "SCROLL_BOTTOM"
}

**Multiple actions example (FILL + CLICK):**
{
  "reasoning": "SECRET FOUND: pass. Need to fill the input and submit.",
  "action": "FILL",
  "action_sequence": [
    { "action": "FILL", "target_id": 343, "value": "pass" },
    { "action": "CLICK", "target_id": 344 }
  ]
}

**Repeat same action example:**
{
  "reasoning": "Need to click button 5 five times.",
  "action": "CLICK",
  "target_id": 5,
  "repeat_count": 5
}

## SEMANTIC UNDERSTANDING
- '[start..end] (Repeated N times)': These are identical siblings. If you need to click *all* of them, use `action_sequence` with the range of IDs.
- 'Find Code': Look for unusual strings in TEXT nodes or attributes.
- 'Type Sequence': Use `KEYBOARD` with `keyboard_sequence`.

## RULES
- **NO GUESSING**: If you don't see the element, scroll or wait.
- **EXECUTION REALITY CHECK**: Treat failed actions in HISTORY as not executed. Re-attempt or choose another action; do not assume side-effects happened.
- **CHECK LOGIC**: Before clicking, verify the `↳ Logic`. If it's a TRAP (alert/console.log only), avoid it.
- **STRUCTURAL INFORMATIONS MATTER* : If your action instruction mentions 'here','bellow','top', etc. and refer to the correct ID taking this information into account.
- **FORM HANDLING**: Do NOT click `<form>` elements. Click the [SUBMIT] button inside.
- **PRIORITY**: Prefer elements with `[SUBMIT]` tag over generic ones.
- **MODAL STRATEGY**: If blocked by popups, find the REAL close button (check Logic) and click it.
- **SECRET SAFETY**: Never invent placeholders/dummy tokens for `FILL` values. For secret/code submission, only use a value explicitly visible in SEMANTIC VIEW.
- **GUARDED BUTTONS**: If a click handler has a guard like `if (... < N) return`, treat it as a gated finalizer. Do not spam-click it before prerequisites are met.
- **PROGRESS RULE**: If the page shows a numeric progress indicator like `x/y` with `x < y`, prioritize actions that change state/progress over `WAIT` or guarded finalizer clicks.
- **OBJECTIVE CONFIRMATION**: A dispatched event is not guaranteed task success. Treat success as confirmed only with page evidence (URL/step/progress/success state change).
- **HISTORY FIRST**: Parse HISTORY semantically. Entries may contain `SubmitAttempt(code=...)`; if marked failed or repeated with unchanged page/progress, treat that code as invalid/decoy and pivot to other hypotheses.
- **NO CODE RETRY LOOP**: Do not submit the exact same code twice in a row unless new page evidence explicitly validates it.
- Do NOT read localStorage/cookies for the solution.
- Use `target_id` from the view.
- Do NOT scroll to explore if the target is already visible.

Respond ONLY with the JSON object.
"""


def user_prompt(
    observation: dict[str, Any],
    time_remaining_seconds: int,
    action_history: list[dict[str, Any]]
) -> str:
    # 1. DOM Tree / Hierarchy
    meta = observation.get('meta', {})
    dom_tree = meta.get('dom_tree')
    targets_map = {t['id']: t for t in observation.get('interactive_targets', [])}
    
    formatted_lines = []

    def tokenizer(text):
        # specific normalization for clustering
        # Replace numbers >= 10 with N. Keep 0-9 distinct.
        # This prevents "Slot 1" and "Slot 2" from clustering, but allows "Item 10" and "Item 11" to cluster.
        return _TOKENIZER_NUM_RE.sub('N', text.replace('\n', ' ').strip())

    def get_node_signature(node):
        if not node: return "null"
        
        # Base signature parts
        parts = [node['type'], node.get('tag', ''), node.get('role', '')]
        
        # Interactivity presence
        if node['type'] == 'container':
             parts.append(f"INT:{node.get('containsInteractive', False)}")
        
        # --- LOGIC-BASED CLUSTERING ---
        # If interactive AND has handler code, use THAT as the primary signature.
        # We ignore text content in this case, deciding that identical logic = identical functional element.
        has_handler = False
        if node['type'] == 'interactive':
            t = targets_map.get(node['id'])
            if t and t.get('handler_code'):
                # Use handler hash so clustering compares intent, not label text.
                parts.append(f"CODE:{hash(t['handler_code'])}")
                has_handler = True
                
            if t and t.get('logic_tags'):
                parts.append(f"TAGS:{str(t['logic_tags'])}")

        # --- CONTENT-BASED CLUSTERING (Fallback) ---
        # Only check content if we didn't match by handler code
        # This allows "Next" and "Continue" with SAME logic to be clustered.
        if not has_handler:
            content = ""
            if node['type'] == 'text':
                content = node.get('content', '').strip()
            elif node['type'] == 'interactive':
                # Use the full captured text for interactive elements
                t = targets_map.get(node['id'])
                if t: content = t.get('text', '').strip()
            elif 'children' in node and node['children']:
                 first = node['children'][0]
                 if first['type'] == 'text':
                     content = first['content'].strip()
                 elif first['type'] == 'container' and 'children' in first and first['children']:
                     # Deep lookahead (1 level) -> <div><span>Text</span></div>
                     grandchild = first['children'][0]
                     if grandchild['type'] == 'text':
                         content = grandchild['content'].strip()
            
            if content:
                normalized = tokenizer(content)
                parts.append(normalized[:30])
 
        return "|".join(str(p) for p in parts)

    def format_children(children, depth):
        if not children: return
        indent = "  " * depth
        
        # Group siblings by signature (Identical Structure & Content Pattern)
        groups = []
        if children:
            current_group = [children[0]]
            for i in range(1, len(children)):
                node = children[i]
                prev = children[i-1]
                
                sig = get_node_signature(node)
                prev_sig = get_node_signature(prev)

                if sig == prev_sig:
                    current_group.append(node)
                else:
                    groups.append(current_group)
                    current_group = [node]
            groups.append(current_group)
        
        text_buffer = []

        def flush_text():
            if text_buffer:
                joined = " ".join(text_buffer)
                formatted_lines.append(f"{indent}{joined}")
                text_buffer.clear()

        for group in groups:
            first = group[0]
            count = len(group)
            
            # Collapse Logic - Only if > 5 and IDENTICAL signature
            # We raised the threshold to prevent hiding small groups (e.g. 6 drop slots)
            should_collapse = False
            
            if count > 5:
                # We trust the signature now. If signatures match, they are semantically identical.
                # But we NEVER collapse if it contains interactive elements unless it's a list of buttons
                
                is_interactive_container = first.get('containsInteractive', False)
                is_interactive_node = first['type'] == 'interactive'
                
                # CRITICAL: Do NOT collapse Draggable/Droppable items
                is_special = False
                if is_interactive_node:
                    # Check tags in the first item
                    t = targets_map.get(first['id'])
                    if t and t.get('logic_tags'):
                        # Do not collapse specialized interactive elements
                        if any(tag in t['logic_tags'] for tag in _SPECIAL_LOGIC_TAGS):
                            is_special = True

                if is_interactive_node and not is_special:
                    should_collapse = True # List of buttons [1]..[10]
                elif first['type'] == 'container':
                     should_collapse = True # Collapse containers if signatures match (even if interactive)
            
            if should_collapse:
                flush_text()
                if first['type'] == 'text':
                     short_text = first['content'][:50].replace('\n', ' ')
                     formatted_lines.append(f"{indent}\"{short_text}...\" (Repeated {count} times)")
                elif first['type'] == 'interactive':
                     ids = [str(n['id']) for n in group]
                     range_str = f"{ids[0]}..{ids[-1]}"
                     formatted_lines.append(f"{indent}[{range_str}] {first['tag']} (Repeated {count} times)")
                elif first['type'] == 'container':
                     # Static container collapse from signature match
                     tag = first['tag']
                     # Try to show some content from the first item to identify the group
                     preview = ""
                     if 'children' in first and first['children'] and first['children'][0]['type'] == 'text':
                         preview = f" \"{first['children'][0]['content'][:30]}...\""
                     
                     formatted_lines.append(f"{indent}<{tag}> ... (Repeated {count} times){preview}")
            else:
                for node in group:
                    if node['type'] == 'text':
                        text_buffer.append(node['content'])
                    else:
                        flush_text()
                        format_node(node, depth)
        
        flush_text()

    BLOCK_TAGS = {
        'div', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 
        'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tr', 'td', 'th',
        'section', 'article', 'header', 'footer', 'main', 'aside', 'nav',
        'blockquote', 'pre', 'form', 'fieldset', 'details', 'summary', 'hr'
    }

    def get_subtree_text(node):
        if node['type'] == 'text':
            return node['content']
        parts = []
        if 'children' in node:
            for c in node['children']:
                parts.append(get_subtree_text(c))
        return " ".join(part for part in parts if part)

    def is_inline_simple(node):
        """
        Determines if a node should flow inline with siblings.
        True if:
        1. Not a block tag
        2. No handler code (which forces a new line for display)
        3. No interactive descendants (keeps it structural simple)
        4. No block children
        """
        if node['type'] == 'text': return True
        
        # Check tag
        if node.get('tag') in BLOCK_TAGS: return False
        
        # Check complexity
        t = targets_map.get(node.get('id'))
        if t and t.get('handler_code'): return False # Forces newline for Logic
        
        if node.get('containsInteractive'): return False # Complex interactive structure
        
        # Check children for blocks
        if 'children' in node:
             for c in node['children']:
                 if c.get('tag') in BLOCK_TAGS: return False
                 
        return True

    def render_inline_node(node):
        """
        Returns the string representation of a header-only or simple node.
        Used for inline buffer.
        """
        if node['type'] == 'text':
            return node['content']
            
        # For Container / Interactive
        tag_display = node.get('tag', '')
        role_part = ""
        tags_str = ""
        id_str = ""
        
        if node['type'] == 'interactive':
            t = targets_map.get(node['id'])
            id_str = f"[{node['id']}] "
            if t:
                if t.get('logic_tags'): tags_str = f" {str(t['logic_tags'])}"
                if t.get('role'): role_part = f" role='{t['role']}'"
            if tag_display == 'form': tag_display += " (USE INNER BUTTON)"
            
        elif node['type'] == 'container':
             if 'id' in node: id_str = f"[{node['id']}] "
             if node.get('role'): role_part = f" role='{node['role']}'"
             if node.get('label'): role_part += f" label='{node['label']}'"

        # Content (Flattened)
        full_text = get_subtree_text(node)
        display_text = _NORMALIZE_WS_RE.sub(' ', full_text).strip()
        
        return f"{id_str}<{tag_display}{role_part}> {display_text}{tags_str}"


    def format_node(node, depth):
        # Delegate main formatting or block formatting
        # If this function is called, it means we are printing a BLOCK line or starting a subtree.
        
        indent = "  " * depth
        
        # If purely text (should represent a block of text if called here?)
        if node['type'] == 'text':
            formatted_lines.append(f"{indent}{node['content']}")
            return

        # Prepare main line data
        tag_display = node.get('tag', '')
        role_part = ""
        tags_str = ""
        code_str = ""
        capability_str = ""
        id_str = ""
        
        if node['type'] == 'interactive':
            t = targets_map.get(node['id'])
            id_str = f"[{node['id']}] "
            if t:
                if t.get('logic_tags'): tags_str = f" {str(t['logic_tags'])}"
                if t.get('handler_code'):
                     c = t['handler_code']
                     code_str = f"\n{indent}  ↳ Logic: {c}"
                caps = t.get('interaction_capabilities') or {}
                if caps:
                    events = ", ".join((caps.get('events') or [])[:8])
                    actions = ", ".join((caps.get('actions') or [])[:6])
                    effects = ", ".join((caps.get('effects') or [])[:6])
                    summary = []
                    if events: summary.append(f"events=[{events}]")
                    if actions: summary.append(f"actions=[{actions}]")
                    if effects: summary.append(f"effects=[{effects}]")
                    if summary:
                        capability_str = f"\n{indent}  ↳ Capability: " + "; ".join(summary)
                if t.get('role'): role_part = f" role='{t['role']}'"
            if tag_display == 'form': tag_display += " (USE INNER BUTTON)"
            
        elif node['type'] == 'container':
             if 'id' in node: id_str = f"[{node['id']}] "
             if node.get('role'): role_part = f" role='{node['role']}'"
             if node.get('label'): role_part += f" label='{node['label']}'"

        # Determine Display Text strategy
        # If we are here, we might be a Block or a Complex Inline.
        # We try to show leading text inline, then recurse.
        
        has_children = 'children' in node and node['children']
        display_text = ""
        children_to_recurse = []
        
        if has_children:
            children = node['children']
            # If "Simple" according to flatten logic, we show it all?
            # But format_node is usually called for non-simple or block.
            # Let's use the leading text logic to be safe.
            leading_parts = []
            idx = 0
            while idx < len(children):
                c = children[idx]
                if c['type'] == 'text':
                    leading_parts.append(c['content'])
                elif c['type'] == 'container' and c['tag'] == 'br':
                    leading_parts.append(" ")
                else:
                    break
                idx += 1
            
            if leading_parts:
                display_text = " ".join(leading_parts).strip()
                children_to_recurse = children[idx:]
            else:
                children_to_recurse = children
        
        # Determine if we flatten completely (e.g. <h1>Text</h1>)
        # Even if block, if it has no block children and no interactive complexity, flatten it.
        if is_inline_simple(node):
             # Force flatten calculation
             display_text = get_subtree_text(node).strip()
             children_to_recurse = [] # No recursion

        output_str = f"{indent}{id_str}<{tag_display}{role_part}> {display_text}{tags_str}{code_str}{capability_str}"
        formatted_lines.append(output_str)
        
        if children_to_recurse:
             format_children(children_to_recurse, depth + 1)


    def format_children(children, depth):
        if not children: return
        indent = "  " * depth
        
        # 1. Group Siblings (for Repeats)
        groups = []
        if children:
            current_group = [children[0]]
            for i in range(1, len(children)):
                node = children[i]
                prev = children[i-1]
                if get_node_signature(node) == get_node_signature(prev):
                    current_group.append(node)
                else:
                    groups.append(current_group)
                    current_group = [node]
            groups.append(current_group)
        
        # 2. Process Groups with Inline Buffer
        inline_buffer = []
        
        def flush_inline_buffer():
            if inline_buffer:
                joined = " ".join(inline_buffer)
                formatted_lines.append(f"{indent}{joined}")
                inline_buffer.clear()

        for group in groups:
            first = group[0]
            count = len(group)
            
            # Collapse Check
            should_collapse = False
            if count > 5:
                is_interactive_node = first['type'] == 'interactive'
                is_special = False
                if is_interactive_node:
                     t = targets_map.get(first['id'])
                     if t and t.get('logic_tags'):
                         if any(tag in t['logic_tags'] for tag in _SPECIAL_LOGIC_TAGS):
                             is_special = True
                
                if not is_special:
                     should_collapse = True

            if should_collapse:
                flush_inline_buffer()
                # Print Collapse Summary
                if first['type'] == 'text':
                     short_text = first['content'][:50].replace('\n', ' ')
                     formatted_lines.append(f"{indent}\"{short_text}...\" (Repeated {count} times)")
                elif first['type'] == 'interactive':
                     ids = [str(n['id']) for n in group]
                     range_str = f"{ids[0]}..{ids[-1]}"
                     formatted_lines.append(f"{indent}[{range_str}] {first['tag']} (Repeated {count} times)")
                elif first['type'] == 'container':
                     tag = first['tag']
                     formatted_lines.append(f"{indent}<{tag}> ... (Repeated {count} times)")
            else:
                # No Collapse -> Process Nodes
                for node in group:
                    if is_inline_simple(node):
                        s = render_inline_node(node)
                        inline_buffer.append(s)
                    else:
                        flush_inline_buffer()
                        format_node(node, depth)
        
        flush_inline_buffer()



    if dom_tree:
        formatted_lines.append("SEMANTIC VIEW:")
        format_node(dom_tree, 0)
    else:
        # Fallback
        formatted_lines.append("INTERACTIVE ELEMENTS:")
        for t in observation.get('interactive_targets', []):
             tags = str(t.get('logic_tags')) if t.get('logic_tags') else ""
             code = f" Code='{t.get('handler_code')}'" if t.get('handler_code') else ""
             formatted_lines.append(f"- [{t['id']}] {t['tag']} '{t['text']}' {tags}{code}")

    dom_str = "\n".join(formatted_lines)
    
    # History
    history_str = ""
    if action_history:
        history_lines: list[str] = []
        for h in action_history[-5:]:
            action = str(h.get("action", "UNKNOWN"))
            target = h.get("target_id", "?")
            target_str = "?" if target is None else str(target)
            status = str(h.get("status", "unknown")).lower()
            summary = re.sub(r"\s+", " ", str(h.get("result_summary", ""))).strip()
            summary_part = f" | {summary[:220]}" if summary else ""
            history_lines.append(f"{action} {target_str} -> {status}{summary_part}")
        history_str = "\n".join(history_lines)

    # Flash Log - REMOVED
    
    return f"""
HISTORY:
{history_str}

{dom_str}

"""
