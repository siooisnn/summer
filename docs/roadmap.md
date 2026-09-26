# summer roadmap

## Direction

summer is the shared memory system. iooi, Telegram, and Claude app are only entry points.

Core rule: memory behavior belongs in summer whenever possible. Entry points may display, cache, or adapt the results, but should not become separate memory systems.

## Near-term implementation

1. Add generic summer tools:
   - `read_xiaoshu_by_date`: exact date lookup for daily xiaoshu entries.
   - `read_layer`: read a layer by layer name, with options for weight, date range, and limits.
   - `search_structured`: structured search results with layer/source/date/title/content/score.

2. iooi should use those tools:
   - Date queries should call `read_xiaoshu_by_date`.
   - Layer-wide requests should call `read_layer`.
   - Fuzzy memory questions should call `search_structured` or `search`.

3. iooi must show visible summer call cards:
   - tool name
   - query/date/layer
   - result count
   - no hidden silent calls in the chat UI

4. Writing should be proposed, not automatic:
   - `propose_memory` creates a pending write.
   - user confirms/edits/rejects.
   - no entry point directly edits/deletes memory without explicit user action.

## Later

- Claude app connector should use the same summer tools.
- First Claude app version should be read-only.
- Write access should only use proposal flow.
- Add backup and recovery UI in summer/iooi.
