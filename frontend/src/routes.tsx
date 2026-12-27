import { Navigate, type RouteObject } from "react-router";
import { NotFound } from "./components/shell/NotFound";
import { PageLoadError } from "./components/shell/PageLoadError";
import { lazyPage } from "./lazyPage";
import { PanelLayout } from "./PanelLayout";
import { BoardView } from "./views/BoardView";
import { MachinesView } from "./views/MachinesView";
import { ProjectDetailView } from "./views/ProjectDetailView";
import { ProjectsView } from "./views/ProjectsView";
import { PullsView } from "./views/PullsView";
import { ReviewQueue } from "./views/project/ReviewQueue";
import { SessionDetailView } from "./views/SessionDetailView";
import { TaskDetailView } from "./views/TaskDetailView";
import { TasksView } from "./views/TasksView";

// The heavy pages, each in a chunk of its own: the code review, the chat, Audit with the LLM
// calls, and Settings. They load when first opened (`PanelLayout` shows the page skeleton
// meanwhile); a route's `handle`, below, is plain data and stays in the panel, so the shell knows
// the page's title before its chunk has arrived. A page and the tabs that are its child routes
// load together.
const ReviewView = lazyPage(() => import("./views/ReviewView").then((module) => module.ReviewView));
const ChatView = lazyPage(() => import("./views/ChatView").then((module) => module.ChatView));
const AuditLogTab = lazyPage(() => import("./views/audit/AuditLogTab").then((module) => module.AuditLogTab));
const LlmCallsTab = lazyPage(() => import("./views/audit/LlmCallsTab").then((module) => module.LlmCallsTab));
const AuditView = lazyPage(async () => {
  const [module] = await Promise.all([import("./views/AuditView"), AuditLogTab.preload(), LlmCallsTab.preload()]);
  return module.AuditView;
});
const IntegrationsPanel = lazyPage(() => import("./views/SettingsView").then((module) => module.IntegrationsPanel));
const AiRolesPanel = lazyPage(() => import("./views/AiRolesPanel").then((module) => module.AiRolesPanel));
const ActionPoliciesPanel = lazyPage(() => import("./views/ActionPoliciesPanel").then((module) => module.ActionPoliciesPanel));
const SettingsView = lazyPage(async () => {
  const [module] = await Promise.all([import("./views/SettingsView"), IntegrationsPanel.preload(), ActionPoliciesPanel.preload(), AiRolesPanel.preload()]);
  return module.SettingsView;
});

/**
 * The panel's routes. A function so the layout can be given `onLoggedOut`;
 * the browser router (App) and the test router (renderWithProviders) share it.
 *
 * A route's `handle` (a `PanelHandle`, components/shell/pageHeading.ts) tells the shell about its
 * page. A page that draws its own `h1` (a `DetailHeader`) sets `handle: { ownsHeading: true,
 * title: "Session" }`, and the shell's page header then shows the title as plain text.
 */
export function panelRoutes(onLoggedOut: () => void): RouteObject[] {
  return [
    {
      element: <PanelLayout onLoggedOut={onLoggedOut} />,
      children: [
        {
          // A page that cannot load (its chunk is gone after a new version went out, or the network
          // dropped) fails here, in the page's place: the shell stays.
          errorElement: <PageLoadError />,
          children: [
            { path: "/", element: <Navigate to="/sessions" replace /> },
            { path: "/sessions", element: <BoardView /> },
            {
              path: "/sessions/:sessionId",
              element: <SessionDetailView />,
              // The page's head card is its own h1; the shell shows the kind of page.
              handle: { ownsHeading: true, title: "Session", shortTitle: "Session" },
            },
            { path: "/pulls", element: <PullsView /> },
            { path: "/tasks", element: <TasksView /> },
            {
              path: "/tasks/:taskId",
              element: <TaskDetailView />,
              // The head card is the page's own h1; the shell shows the kind of page.
              handle: { ownsHeading: true, title: "Task", shortTitle: "Task" },
            },
            {
              path: "/pulls/:pullId",
              element: <ReviewView />,
              // The head card is the page's own h1; the shell shows the kind of page.
              handle: { ownsHeading: true, title: "Code review", shortTitle: "Code review" },
            },
            { path: "/machines", element: <MachinesView /> },
            { path: "/projects", element: <ProjectsView /> },
            {
              path: "/projects/:slug",
              element: <ProjectDetailView />,
              // The head card is the page's own h1; its tabs are `?tab=` of this one route.
              handle: { ownsHeading: true, title: "Project", shortTitle: "Project" },
            },
            { path: "/review", element: <ReviewQueue /> },
            // One page for all three routes (the list, a new conversation, one conversation): the
            // children draw nothing, so starting a conversation keeps ChatView mounted in the middle
            // of its first answer. On a phone each is its own screen.
            {
              path: "/chat",
              element: <ChatView />,
              children: [{ path: "new" }, { path: ":conversationId" }],
            },
            // Audit's two tabs share a page with the tab links; the log is the index.
            {
              path: "/audit",
              element: <AuditView />,
              children: [
                { index: true, element: <AuditLogTab /> },
                { path: "llm", element: <LlmCallsTab /> },
              ],
            },
            // Settings' two tabs are routes under one page; Integrations is the index.
            {
              path: "/settings",
              element: <SettingsView />,
              children: [
                { index: true, element: <IntegrationsPanel /> },
                { path: "actions", element: <ActionPoliciesPanel /> },
                { path: "ai", element: <AiRolesPanel /> },
              ],
            },
            // A page the person did not ask for: focus goes to its title.
            { path: "*", element: <NotFound />, handle: { title: "Page not found", shortTitle: "Not found", outsideNav: true, focusTitle: true } },
          ],
        },
      ],
    },
  ];
}
