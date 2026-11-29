# Design Doc: "Retro Hardware" direction

Design language for the event registration app (Prompt, Booking, Event view, Ticket), derived from two inspirations:

1. **Retro AI Chat component**: an 80s piece of hardware. Cream plastic chassis, amber CRT screen, chunky keys that press down, a rotary knob, engraved labels, a VU meter, and a modem chirp.
2. **Chrome coin icons** ([`inspiration/chrome-coins.webp`](inspiration/chrome-coins.webp)): saturated, flat, glyph-on-colour discs set in thick polished chrome rims, standing in slots on brushed-metal pillars. One coin is lifted and lit as the "selected" item.

> **Status:** implemented as a CSS port (Path A in section 9). This supersedes the earlier Apple-style direction. Not built: the rotary knob (the app has no ticket types for it to choose between). Section 11 lists what changed after real-device testing.
> **Assumption:** the four pasted references were identical (the Retro AI Chat component), so I mapped the labels *prompt / booking / event view / ticket* to the four screens below. Say so if you meant something else.

---

## 1. Principles

| Principle | Meaning in practice |
| --- | --- |
| **It is a device, not a page** | Every primary task happens inside a physical-looking object with a chassis, a screen and controls. |
| **Every control has weight** | Buttons are keys: raised skirt, 3px press travel, a click sound. Nothing is flat-and-ghostly except tertiary text links. |
| **The screen speaks, the plastic labels** | Dynamic content (what the user types, status, results) is phosphor text on glass. Static labels are engraved into the plastic. |
| **One bright thing at a time** | Cream and charcoal carry the page. Colour is reserved for the accent key, status lights and the coin icons. |
| **Delight is optional, never required** | Sound, flicker, scan-lines and the typing animation are all switchable and respect `prefers-reduced-motion`. |

## 2. Colour tokens

Taken directly from the component defaults, plus the coin palette sampled from the inspiration image.

### Hardware
| Token | Value | Use |
| --- | --- | --- |
| `--body` | `#E6E0D3` | Plastic chassis, key caps (keys lighten it 35%) |
| `--ink` | `#221F1B` | Text on plastic (auto-flips to `#F4F0E8` if the body is dark) |
| `--screen` | `#17120B` | CRT glass |
| `--phosphor` | `#FFB23E` | Text on glass. Alternatives: green `#33FF99`, white `#F4F4F0` |
| `--accent` | `#E8692C` | SEND/primary key, status dot, knob pointer. Text on it: `#FFFAF2` |
| `--led-on` | `#5BD46A` | Power / OK light |
| `--bg` | theme `background` | Page. Shows a faint dot grid (22px) masked to an ellipse |

### Coin palette (event icons and categories)
| Name | Hex | Sample use |
| --- | --- | --- |
| Amber | `#F29A2E` | Featured / selected, tickets, wallet |
| Vermilion | `#E8701A` | Design, workshops |
| Red | `#E8222B` | Music, live sessions |
| Green | `#16A34A` | Code, talks |
| Teal | `#1A9CC0` | Games, social |
| Blue | `#1D5FE0` | Media, venue |
| Violet | `#8B22E0` | Chat, networking |

Glyphs on coins are **white, 2px rounded stroke** (Lucide). Rim is a polished-chrome gradient: `#FFFFFF → #8A8D93 → #1E2024 → #D9DCE0 → #FFFFFF` over a conic sweep, ~10% of the coin diameter thick, plus a dark inner shadow ring where the colour meets the rim.

### Status colours (on glass, not on plastic)
Success = phosphor green `#5BD46A`, duplicate = amber `#FFB23E`, error = `#FF5A4E`. Always paired with a word and a glyph, never colour alone.

## 3. Typography

| Role | Spec |
| --- | --- |
| **Headline** | System sans, weight 650, line-height 1.02, tracking −0.035em, `clamp(2.4rem, 5.6vw, 4.4rem)` (mobile `clamp(2rem, 9vw, 2.6rem)`), max width 15ch, `text-wrap: balance` |
| **Sub-headline** | Sans 17px / 1.55, 62% of current colour, max 46ch |
| **Eyebrow pill** | Mono 600 11px, uppercase, tracking 0.16em, pulsing accent dot |
| **Engraved label** | Mono 700 **10px**, uppercase, tracking 0.18em, with a 1px light "emboss" shadow |
| **Screen text** | Mono 500 18px / 1.5 (mobile 16px), phosphor colour, 3-layer glow `0 0 1px / 8px / 18px` |
| **Screen header line** | Mono 500 11px, tracking 0.12em, 55% opacity, e.g. `EVENT · REGISTRATION · READY.` |
| **Key caption** | Sans 800 13px, tracking 0.08em, uppercase for primary; sans 600 13px for secondary |

Stacks: `ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif` and `ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace`. No web fonts to load.

## 4. Materials and depth

- **Chassis:** vertical gradient (body +28% white → body → body −6%), overlaid with two SVG noise textures (dark speckle + light sheen) for moulded plastic. Radius 24 (mobile 18). Depth is a **6-step hard shadow stack** (`0 1px…0 6px`, each slightly darker) plus a soft ground shadow (`0 34px 60px -22px rgba(0,0,0,.5)`).
- **Bezel:** screen sits in a recessed dark frame (inner shadow `inset 0 2px 5px rgba(0,0,0,.65)`) with a 1px highlight on the lower lip.
- **Glass:** radial gradient (screen, tinted 6% phosphor at centre, darker at edges), inset vignette, 3px scan-line pattern, a slow rolling brightness bar (7s), a diagonal reflection in the top-left 40%.
- **Screws:** four 7px corner screws with randomly rotated slots. Hidden on compact.
- **Chrome rim (coins):** see colour section; adds a specular highlight arc at upper-left and a dark lower-right.
- **Brushed pillar (event view):** `#6E7075` base with a vertical 1px highlight on each edge and a soft white bloom behind the raised coin.

## 5. Components

### 5.1 Key (button)
Raised cap with a 4px darker skirt and a 5px black hairline. **Pressed:** `translateY(3px)` and the skirt collapses to 1px in 70ms. Disabled: no travel, 82% opacity.
- *Primary key:* accent colour, 44px tall, 24px side padding. Caption + `corner-down-left` glyph.
- *Secondary key:* tinted body colour.
- *Suggestion key:* 36px, radius 8, with a small `F1…F6` badge; click types its text onto the screen.
- **Hit target:** every key, including the small ones, is at least **44px** tall.

### 5.2 Screen (input and output)
Phosphor text on glass with block caret. While empty and unfocused it **types example prompts** and deletes them. Header line shows live state (see 5.4). Click anywhere on the glass to focus.

### 5.3 Rotary knob
46px, 3 detents (-60°, 0°, +60°). Drag, click to advance, or arrow/Home/End keys. `role="slider"` with `aria-valuetext`. Labels above it show the detents with an accent dot on the active one. **Used for:** ticket type on Booking, day on Event view.

### 5.4 Status display and VU meter
26px glass strip on the chassis top-right. States: `READY` → `INPUT 012` → `TRANSMIT` (progress line fills over 1.1s) → `SENT ✓` for 2.4s. A 10-bar VU meter jumps on keystrokes and decays.

### 5.5 Engraved label
See typography. Sits **on plastic**, never on glass. Always above or beside the control it names.

### 5.6 Chrome coin
Colour disc + white glyph + chrome rim. **Idle** in a slot, tilted ~8–12° and partly sunk behind the pillar's top lip. **Selected/hover:** lifts out of the slot, rotates to face front, scales to ~1.25 and the pillar below blooms with light. Used as the category/feature icon on the Event view and as a tiny 16px glyph-only variant elsewhere.

### 5.7 Sound (optional)
Key click (~30ms noise burst + low tone), thunk on SEND, detent tick on the knob, 1.1s square-wave "modem" chirp on submit. Off by default for staff pages (`sound={false}`); on for attendee pages. Never autoplay; the audio context starts on first interaction.

### 5.8 Motion
Entrance: fade + 14px rise, 0.7s `cubic-bezier(.2,.7,.2,1)`, staggered 0 / 0.06 / 0.10 / 0.14 / 0.22 / 0.28s (eyebrow, headline, sub, device, suggestions, hint line). With `prefers-reduced-motion`: no entrance, no flicker, no rolling bar, no typing animation (static prompt rotates every 4s), no knob spring.

## 6. Screens

### 6.1 Prompt (landing)
The component almost as-is: it is the first screen.
- Eyebrow: `REGISTRATION OPEN`
- Headline: the event name (`Your Event Name`), sub-line with date and venue.
- **Screen** types prompts like `Register me for the event`, `What's the schedule?`, `Where is the venue?`
- **Suggestion keys:** `Register`, `See the schedule`, `Find the venue`, `My ticket`. `Register` goes to Booking; the others to Event view / Ticket lookup.
- Primary key `SEND` is relabelled `START`. Free text is not sent to an AI; it is matched to the four intents, falling back to Booking.
- Hint line: `↵ start · F1–F4 shortcuts`.

### 6.2 Booking (registration)
The same device, but the CRT is a **four-line form**:

```
EVENT-1 · REGISTRATION · STEP 2/4
> NAME ........ Jane Appleseed█
> EMAIL ....... _
> ORGANIZATION  _
> PHONE ....... _
```
- Fields are screen lines (mono, phosphor). Focused line has the block caret. Tab/Enter moves down; Enter on the last line submits. Underlying elements are real `<input>`s with `<label>`s (visually engraved-style), so autofill, password managers and screen readers work.
- Validation errors appear **on the screen** in red phosphor below the line (`! ENTER A VALID EMAIL`) and are also `aria-describedby`.
- The status display counts completed fields (`INPUT 3/4`); the VU meter pulses per keystroke.
- **Knob** below the screen: ticket type (`Standard / Student / VIP`). Hide the knob if the event has one type.
- **Primary key:** `REGISTER`. Press → status `TRANSMIT`, modem chirp, then navigate to Ticket.
- Honeypot field stays off-screen. Duplicate email → amber line `! ALREADY REGISTERED`.

### 6.3 Event view
Information page. Uses the **coin and pillar** inspiration rather than the chassis.
- A horizontal row of **chrome coins in slots** on metal pillars: Date (amber `calendar`), Venue (blue `map-pin`), Schedule (green `clock`), Speakers (violet `mic`), Tickets (red `ticket`), Sponsors (teal `users`).
- The selected coin is lifted and lit; below the row a **CRT panel** shows that item's details in phosphor text (e.g. venue address, a timeline list for Schedule).
- Selection via click, arrow keys (roving tabindex, `role="tablist"`), or the knob. Coins have visible text labels beneath on compact, and tooltips on desktop.
- Primary key: `GET YOUR TICKET`.
- Staff variant (`/admin`): coins become stat tiles (Registered, Checked-in, Expected) and the attendee table renders on a large CRT with a filter line `> FILTER █`. Row actions are small keys.

### 6.4 Ticket
A **plastic hardware tag**, taller than wide, in the same chassis materials.
- Top strip: brand mark, `ADMIT ONE`, power LED (green once checked in).
- **Screen:** attendee name, organisation, ticket ID in mono (`TKT-18545DF790E4`) and header line `REGISTERED · 2027-03-20`.
- **QR on a white plate** set into the bezel (recessed 2px, 6px white quiet zone; QR itself stays black-on-white at full contrast for scanners). Never apply glow, scan-lines or tint over the QR.
- Dashed perforation (existing 2px dashed line) separates the stub: date, venue.
- Keys: `SAVE QR` (download) and `RESEND EMAIL`.
- **Check-in result states** on the staff scanner use the status display and the whole screen: green `CHECKED IN`, amber `ALREADY IN · 09:41`, red `NOT FOUND`, with the matching sound (thunk / double detent / low buzz) and device vibration.
- **Email version:** email clients ignore most CSS, so it is the same layout flattened: cream card, charcoal mono ticket ID, white QR plate, one orange button-style link, no shadows beyond a 1px border.

## 7. Layout and responsiveness

- Page max width 980px; device max width 720px (`width` prop, clamp 320–1200).
- **Compact mode** triggers from the *device's* width (<540px), not the viewport: smaller type, no screws, no speaker grille, 6-bar VU, knob labels collapse to the active one, suggestion keys become a 2-column grid, `TRANSMIT` label becomes `SEND`.
- Event-view coin row scrolls horizontally with scroll-snap below 640px, keeping the selected coin centred.
- Safe-area padding on iOS (`viewport-fit=cover`).

## 8. Accessibility

- **Text contrast:** screen text (`#FFB23E` on `#17120B`) is ~10:1. Engraved labels use 80% ink (`--label`) and the dimmer variant 70% (`--label-dim`), both above 4.5:1 on cream; placeholder text on the CRT is 70% phosphor.
- All controls are real `<button>`/`<input>` elements or have a role and keyboard handler; focus ring is a 2px accent outline with 3px offset.
- Colour is never the only signal; status is always text + glyph.
- Respect `prefers-reduced-motion` (section 5.8) and provide a **sound toggle** that persists.
- Scan-lines and glow must never reduce legibility of user-entered text: user text is rendered at full opacity; only the *ghost prompt* is dimmed.
- Don't trap focus in the screen: `Esc` blurs it; `Ctrl/⌘ K` refocuses it.

## 9. Implementation notes for this repo

The reference component is **React + Tailwind + shadcn** (`components/ui/retro-ai-chat.tsx`, `@/` alias). This app is currently **Flask + Jinja + plain CSS**, so there are two paths:

| Path | Work | Trade-off |
| --- | --- | --- |
| **A. Port to CSS (recommended)** | Move the tokens in section 2 into `static/style.css` as custom properties; recreate chassis/key/knob/screen as CSS classes; keep ~60 lines of vanilla JS for the typing animation, knob, and sound. Files touched: `static/style.css`, `static/checkin.js` (+ new `static/device.js`), all templates. | No build step, stays one small Python app. |
| **B. React frontend** | Add a Vite + React + TypeScript + Tailwind + shadcn project (`components.json`, `components/ui/` as the shadcn default so imports like `@/components/ui/…` resolve), drop in the component, and turn Flask routes into a JSON API. | Full reuse of the component, but a second toolchain and a rewrite of templates. |

If B: the `/components/ui` folder matters because shadcn's CLI, generated components, and the `@/components/ui/*` alias all assume it; putting components elsewhere breaks `npx shadcn add …` and import paths. Icons come from `lucide-react` (`calendar`, `map-pin`, `clock`, `mic`, `ticket`, `users`, `paperclip`, `corner-down-left`). No photos are needed; no Unsplash assets are required by this design.

Suggested build order: tokens → chassis/key/screen primitives → Booking → Ticket (and email) → Staff check-in → Event view with coins → Prompt landing.

## 10. Open decisions

1. Path A (CSS port) or B (React/shadcn)?
2. Should the **staff scanner** use the retro device too, or stay a plain, fast utility UI? (Recommendation: restyle but turn sound off, and keep the camera view un-themed.)
3. Real **ticket types** (for the knob), or one type only?
4. Is the **Prompt** screen a real entry point, or should `/` go straight to Booking?
5. Light-only, or also a dark chassis variant (`#2A2824` body, same screen)?

## 11. Changes since the first draft

Found by building it and testing on real iOS Safari, a 320px viewport and with keyboard-only navigation.

**New screens and components**
- **Walk-in** (`/walkin`) registers and checks in at the door. Same CRT form, no transmit animation, ends on a success CRT with a scannable QR.
- **Edit attendee** (`/admin/edit/<id>`) for fixing typos; changing the email sends the ticket to the new address.
- **Privacy notice** (`/privacy`), a plain document card (`.doc`) rather than a device, plus a **consent checkbox** drawn on the CRT (22px phosphor square, glowing, keyboard focus ring).
- **Resend my ticket** (`/resend`), a narrow device with one email line.
- **Staff sign-in** asks for a name and a PIN; the name appears in the activity list.
- **Undo last check-in** key on the scanner, **search and pagination** on the attendee list, **Duplicate?** tag when two registrations share a phone number, and a notice strip (`.notice`) for setup problems and failed emails.
- **Print ticket**: `@media print` strips the chassis and screen effects so the ticket prints black on white.

**Behaviour changes**
- On phones the keyboard's Enter key moves to the next line (`enterkeyhint="next"`, `"go"` on the last) instead of submitting half a form; after a failed submit focus jumps to the first error.
- The status strip is `aria-hidden`; a separate polite live region (`#announce`) speaks only meaningful events, so screen readers are not flooded by `INPUT 3/4`.
- Focus is shown with an orange ring around the whole bezel plus a highlighted line.
- A skip link is the first tab stop.

**Layout rules learned**
- Compact layout is driven by the **device wrapper's** width (a container query), so narrow devices (login, resend, ticket) get it too. At 380px and below the stat tiles stack as rows.
- On screens up to 480px the nav drops the event name (the page shows it) so the links never clip.
- Table cells must stay real table cells: action keys live in a grid *inside* the cell, in two equal columns so every row lines up, and sit above the scanlines.
- Browsers without `color-mix()` fall back to flat colours via `@supports`.
