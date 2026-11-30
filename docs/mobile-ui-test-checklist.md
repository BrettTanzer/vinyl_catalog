# Mobile UI Manual Test Checklist

Actual iPhone testing is still required. These checks do not certify Safari
behavior or device-specific accessibility.

## Responsive layout

- [ ] iPhone Safari portrait at 320 CSS pixels has no horizontal page scroll.
- [ ] iPhone Safari portrait at the device's larger supported width remains readable.
- [ ] iPhone Safari landscape keeps primary actions reachable.
- [ ] iPad portrait and landscape remain usable.
- [ ] Narrow desktop browser windows use stacked cards rather than desktop tables.

## Keyboard and touch

- [ ] On-screen keyboard does not hide the active field or primary action indefinitely.
- [ ] Ordinary page scrolling remains possible while a keyboard is open.
- [ ] All buttons and native controls have touch-sized targets.
- [ ] Tab navigation reaches search, candidate, form, confirmation, and record controls.
- [ ] Visible focus is present for keyboard focus.

## Accessibility

- [ ] VoiceOver can identify each form label and relationship.
- [ ] Dynamic loading and success text is announced.
- [ ] Errors are announced and remain associated with their context.
- [ ] Candidate and comparison selection are understandable without artwork.
- [ ] Status is not communicated only by color.

## Search and candidates

- [ ] Barcode search works.
- [ ] Artist and title search works.
- [ ] Catalog-number search works, including optional label.
- [ ] Direct Discogs Release ID works.
- [ ] Loading, no-result, provider, authentication, rate-limit, and network states are clear.
- [ ] Candidate artwork may be missing without hiding candidate metadata.
- [ ] Selecting a candidate, comparing candidates, and continuing can be distinguished.

## Compare and preview

- [ ] Comparison fields are readable on iPhone.
- [ ] No release is automatically chosen.
- [ ] Pressing questions are guidance, not confirmations.
- [ ] Preview states that it does not save or allocate a VINYL ID.
- [ ] Unsupported mapping warnings prevent import.

## Copy details and import

- [ ] Location loads from the API.
- [ ] Non-On-Loan locations hide and clear stale loan fields.
- [ ] On Loan visibly requires loaned_to.
- [ ] Ungraded and all approved grades are available.
- [ ] Sealed and playable status can disagree.
- [ ] Confirmation starts unchecked.
- [ ] Repeated tapping cannot start multiple imports.
- [ ] Import failure preserves Copy details and never displays a VINYL ID.

## Completion

- [ ] Successful import shows the assigned VINYL ID prominently.
- [ ] Artist, album, and release details are displayed.
- [ ] Complete-record view retrieves the aggregate API record.
- [ ] Catalog Another resets temporary workflow state.
- [ ] Refreshing the unfinished workflow resets it safely.

## Data and text edge cases

- [ ] Slow Discogs responses show loading state and timeout behavior.
- [ ] Missing artwork does not break candidate or completion cards.
- [ ] Long artist, album, catalog-number, and track text wraps without horizontal scroll.
