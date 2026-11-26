import type { MessageKey } from "./vi";

// The English catalog: the same keys as vi.ts, which the type below enforces.

export const en: Record<MessageKey, string> = {
  "app.name": "Creative Workspace",
  "frame.skip": "Skip to the main content",
  "frame.user": "Signed in as {login}",
  "frame.signOut": "Sign out",
  "frame.theme": "Theme",
  "frame.theme.dark": "Dark",
  "frame.theme.light": "Light",
  "frame.lang": "Language",
  "lang.vi": "Tiếng Việt",
  "lang.en": "English",

  "nav.label": "Primary",
  "nav.home": "Home",
  "nav.threads": "Threads",
  "nav.crew": "Crew",
  "nav.video": "Video",
  "nav.curator": "Curator",
  "nav.graph": "Graph",
  "nav.library": "Library",
  "nav.soon": "{label}, coming soon",

  "signin.lead": "Your creative workspace and a crew of six agents.",
  "signin.action": "Sign in with your company account",

  "home.greeting": "Hello, {name}.",
  "home.lead": "Every campaign is a thread. A crew of six agents works with you and waits for you where a person decides.",
  "home.openThreads": "Open threads",
  "home.openLibrary": "Open the library",
  "home.crew": "Your crew",

  "agent.lead.role": "Plans the campaign and hands out the work",
  "agent.brand.role": "Keeps the voice and rules of the brand brain",
  "agent.compliance.role": "Reads everything first, masks confidential data",
  "agent.copy.role": "Writes headlines, PR and scripts",
  "agent.visual.role": "Moodboards, key visuals and storyboards",
  "agent.producer.role": "Runs the seven gates and the sign-offs",

  "page.campaigns": "Campaigns",
  "page.brandBrain": "Brand brain",
  "page.prompts": "P.O.P prompts",
  "page.review": "Approvals",
  "page.curator": "Curator",
  "page.dashboard": "Executive dashboard",
  "space.none": "You are not in a brand space yet: ask an admin to add you.",

  "library.lead": "Knowledge and assets shared by the brand spaces.",
  "library.brandBrain": "The five layers of the brand's knowledge, synced with the hub.",
  "library.prompts": "Versioned P.O.P prompt templates.",
  "library.dashboard": "Campaign figures for the leadership.",
  "library.review": "The seven gates and the three-tier sign-off.",

  "threads.label": "Threads",
  "threads.new": "New thread",
  "threads.needsYou": "Needs you, {count}",
  "threads.working": "Crew working, {count}",
  "threads.empty": "No threads yet.",

  "composer.label": "Message the crew",
  "composer.placeholder": "Message the crew. Type @ to call an agent, / to run an action",
  "composer.send": "Send",
  "composer.suggestions": "Suggestions",
  "composer.askFirst": "Ask before acting",
  "action.score": "Score the angle",
  "action.checkDlp": "Check DLP before sending",
  "action.brief": "Summarise the brief",

  "events.switch": "Agent events",
  "events.by": "by {agent}",
  "waiting.title": "Waiting on you",
  "artifact.label": "Artifact",
  "artifact.version": "Version {n}",
};
