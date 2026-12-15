import { Navigate, type RouteObject } from "react-router";
import { NotFound } from "./components/shell/NotFound";
import { PanelLayout } from "./PanelLayout";
import { BoardView } from "./views/BoardView";
import { AuditView } from "./views/AuditView";
import { ChatView } from "./views/ChatView";
import { MachinesView } from "./views/MachinesView";
import { ProjectDetailView } from "./views/ProjectDetailView";
import { ProjectsView } from "./views/ProjectsView";
import { ReviewQueue } from "./views/project/ReviewQueue";
import { ActionPoliciesPanel } from "./views/ActionPoliciesPanel";
import { SessionDetailView } from "./views/SessionDetailView";
import { IntegrationsPanel, SettingsView } from "./views/SettingsView";
import { ReviewView } from "./views/ReviewView";
import { TaskDetailView } from "./views/TaskDetailView";
import { TasksView } from "./views/TasksView";
import { AuditLogTab } from "./views/audit/AuditLogTab";
import { LlmCallsTab } from "./views/audit/LlmCallsTab";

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
        { path: "/", element: <Navigate to="/sessions" replace /> },
        { path: "/sessions", element: <BoardView /> },
        {
          path: "/sessions/:sessionId",
          element: <SessionDetailView />,
          // The page's head card is its own h1; the shell shows the kind of page.
          handle: { ownsHeading: true, title: "Session", shortTitle: "Session" },
        },
        { path: "/tasks", element: <TasksView /> },
        {
          path: "/tasks/:taskId",
          element: <TaskDetailView />,
          // The head card is the page's own h1; the shell shows the kind of page.
          handle: { ownsHeading: true, title: "Task", shortTitle: "Task" },
        },
        {
          path: "/tasks/:taskId/review",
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
          ],
        },
        // A page the person did not ask for: focus goes to its title.
        { path: "*", element: <NotFound />, handle: { title: "Page not found", shortTitle: "Not found", outsideNav: true, focusTitle: true } },
      ],
    },
  ];
}
