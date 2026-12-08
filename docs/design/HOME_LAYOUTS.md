# Home layout: Start

**Phase 2.5 (owner decision, 2026-11-09): Start is the only home layout.** Classic is closed: the switch at the
foot of the page and the stored choice (`qstudio.home-layout`) are gone. The plain arrangement below remains
only where there are no templates to open. This page keeps the reasoning that led to Start.

Before Phase 2.5 the home screen had two layouts, switched at the foot of the page:

- **Classic**: the wordmark, Create new project and Ask Aiden, recent projects, and Aiden beside them.
- **Start**: the same actions with a smaller Aiden, then **Start from a working example**: six featured
  templates as cards, filterable by category, each opening as a new project in one click. Recent projects
  and the links sit below.

## Why a Start layout

What the guidance we found agrees on (2026-11-06; practitioner guides, not controlled studies):

- The first screen is where onboarding succeeds or fails; a blank screen with only "create" lengthens the
  time to the first useful result ([Userpilot, empty states in SaaS](https://userpilot.com/blog/empty-state-saas/);
  [Kompassify, empty states guide](https://kompassify.com/blog/empty-states-guide)).
- An empty state should lead to an action and show what the area looks like with real content
  ([Smashing Magazine, empty states in onboarding](https://smashingmagazine.com/2017/02/user-onboarding-empty-states-mobile-apps)).
- For creative tools, a filled example the user can change shows value better than explanation; samples
  should be clearly samples ([UX pattern library, onboarding](https://theuxshop-project.pages.dev/patterns/onboarding)).

How the Start layout applies it:

- Each card draws the template's own graph (its nodes and edges as laid out), so you see what you will get.
- Every template runs as shipped and is checked against an exact answer in CI (`tests/acceptance/test_templates.py`);
  the card says so, and an opened template keeps its "Created from template" note.
- One click makes a new project (named after the template, numbered if the name is taken) with the workflow in it.

Classic stays the default until a viewer picks Start; the switch is one click on the page.
