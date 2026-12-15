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
import { ActionPoliciesView } from "./views/ActionPoliciesPanel";
import { SessionDetailView } from "./views/SessionDetailView";
import { SettingsView } from "./views/SettingsView";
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
        { path: "/sessions/:sessionId", element: <SessionDetailView /> },
        { path: "/tasks", element: <TasksView /> },
        { path: "/tasks/:taskId", element: <TaskDetailView /> },
        { path: "/tasks/:taskId/review", element: <ReviewView /> },
        { path: "/machines", element: <MachinesView /> },
        { path: "/projects", element: <ProjectsView /> },
        { path: "/projects/:slug", element: <ProjectDetailView /> },
        { path: "/review", element: <ReviewQueue /> },
        // One optional segment: starting a conversation keeps the page mounted.
        { path: "/chat/:conversationId?", element: <ChatView /> },
        // Audit's two tabs share a page with the tab links; the log is the index.
        {
          path: "/audit",
          element: <AuditView />,
          children: [
            { index: true, element: <AuditLogTab /> },
            { path: "llm", element: <LlmCallsTab /> },
          ],
        },
        { path: "/settings", element: <SettingsView /> },
        // Settings -> Actions on its own (the hard-floor tooltips point here).
        { path: "/settings/actions", element: <ActionPoliciesView /> },
        // A page the person did not ask for: focus goes to its title.
        { path: "*", element: <NotFound />, handle: { title: "Page not found", shortTitle: "Not found", outsideNav: true, focusTitle: true } },
      ],
    },
  ];
}
