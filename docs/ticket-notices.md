# Ticket notices

When a ticket filed from a chat ends, the daemon (`follow_tickets` in
`daemon/divan/server.py`) sends `ustabasi.follow_message(f)` into that
chat through `sessions.send`. It is stored and replayed as an ordinary
`message.user` event (`{text, attachments: []}`, plus `queued: true` when it
arrived during a running turn). That is what wakes the agent, and the stored
text is not changed. The text is the only marker, so clients pick out a notice
by its fixed shape and draw it differently.

## The format

```
🔔 ustabasi #<N> <state words>: <title>

<report: one or more lines>
<fact lines, optional>

You filed this ticket from this chat and … `ustabasi show <N>` has the details.
<anything the person added to the same message, optional>
```

- `<state words>` run to the first colon and map to a state: `is done` means **done**, `is asking something` means **blocked** (the report is the question), `failed` means **failed** (the report is the error), and `CI is red` (stored as `ci` before) means **ci**: the work merged, the CI run after it failed. Any other words are a **note**, the queue's housekeeping about the ticket; it is drawn as a notice with no verdict, a still ring and no pill.
- Only the four ticket outcomes reach the chat a ticket was filed from (`FOLLOW_KINDS` in `daemon/divan/ustabasi.py`); the rest go to a queue chat. When the queue's first line carries the news (a red CI), the daemon puts it at the top of the report.
- The head must be the first line. The title runs to the end of that line.
- The last paragraph is the **agent instruction**. It starts with `You filed this ticket from this chat and ` (or, in a queue chat, `The ticket queue (ustabasi) sent this to `) and ends with `` `ustabasi show <N>` has the details. ``. Older notices say "Yakup is waiting … Tell him" in the middle, so only the start and the end are matched. The `<N>` here must match the head's `<N>`. If it doesn't, or the paragraph is missing, the message is **not** a notice.
- **Fact lines** are the trailing lines of the report that the queue appends: `🔀 ` (merge result), `⏳ ` (merge waited), `🤝 ` (conflict settled), and `branch <name> · ` (branch, commit count, worktree).
- Text after the instruction is the person's own words (a note steered into the same turn). It is shown as their bubble.
- A message with attachments is never a notice.

The reference parser is `web/src/lib/notice.ts` (`ticketNotice`). Its fixtures
in `web/scripts/notice-fixture.js` are copied from stored events (#157, #139,
#152), along with the controls that must stay plain messages.

## The presentation

`Notice` in `web/src/components/Timeline.tsx` draws a recognized notice as a
capsule task row (`web/src/components/TaskRow.tsx`, the same row as a filed
ticket's chip, below):

- **Collapsed:** a 44px capsule across the conversation. It holds the status badge (a green check for done, a red cross for failed, a warn-toned mark for blocked), the title (one line, ellipsis), `queued` when queued, the mono `#N`, a pill (Completed / Needs an answer / Failed / CI red, in the ok / warn / danger / danger tone; Failed carries a retry glyph; a note has none; the notice's own word for a finished ticket stays Done, which is what the row says first to a screen reader), and a chevron. In the DOM the state word comes first, then `#N`, then the title, which is the order a screen reader says them. The whole row is one native `button` with `aria-expanded` and `aria-controls`, so Enter and Space work.
- **Expanded:** the chevron turns over, the corners tighten from 22px to 14px, and an inline region drops out under the row behind a thin rail: the report as plain text with line breaks kept, then the fact lines in mono, each line fading in after the one before. Activating the row again folds it back up.
- **Motion:** rows fade up as they arrive (filed together, 80ms apart), a running ring turns, a badge pops in, and the dropdown opens and folds in 300ms on `cubic-bezier(0.23, 1, 0.32, 1)`. Under `prefers-reduced-motion` none of it moves and the dropdown is simply open or shut.
- The agent instruction is never drawn in either state.

The queue writes the report and the fact lines in its owner's language
(`owner_language`, worded from a language pack, English where there is none);
only the fact-line prefixes above, the head and its status word are fixed. Where the screen is
shown in another language, neither is drawn: the opened row holds one line
saying the reply below tells what came of it (`noticeToldBelow`, the phone's
`tnToldBelow`), since the agent answers the notice in the person's language,
and **Go details**.

The native client should read the same format and keep the same rules:
recognize a notice only when both ends match, never show the instruction, and
show the person's trailing words.

## The phone

`app/src/notice.ts` is the same reader, and `scripts/test-notice.cjs` (in the
app's `npm test`) holds it to the web's answers on the fixtures above.
`UserBubble` in `app/src/components/chat.tsx` draws a recognized notice with
`TicketNoticeRow`:

- **Collapsed and expanded:** the same capsule task row as the web (`app/src/components/task-row.tsx`): badge, title, mono `#N`, pill and a turning chevron, then the report as selectable text and the fact lines in mono under a rail, and **Go details**. The row is one `Pressable` with `accessibilityState.expanded`. Each mount starts collapsed. With Reduce Motion on, nothing spins, staggers or drops.
- The agent instruction is never drawn; the person's trailing words are their own bubble; a message with attachments stays a plain bubble. In another language than English the report and fact lines are not drawn either (above).

### Tickets the chat filed

The chip under a tool call that filed a ticket (`#N queued: …`, `CardLink`)
and an opened notice behave the same way on both clients: the first tap opens
the ticket inline in the chat (number, column, title, the card's latest detail —
what its agent last said, else its summary), and only its **Go details** button
navigates — to the card on the board when there is one, otherwise to the bare
ticket (`ticketRoute` on the phone). An open row follows the card: when only its
latest detail changes, the row says the new one.

A filed ticket's row shows its real state (`app/src/task-row.ts`,
`web/src/lib/task-row.ts`): the board card's agent status where the ticket has a
card, else the card's column; with no card, the ticket's own status in the
queue's `ustabasi.list`, which both clients ask while the chat has filed
something; with neither, a still ring and only `Ticket #N`. Queued is a still
ring, running a turning ring with the round inside, and done, failed and blocked
the notice's badges and pills (a finished ticket's pill says Completed).
Tickets filed in one turn stack 8 apart.
