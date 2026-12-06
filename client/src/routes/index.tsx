import { ReactNode } from "react";
import { Navigate, RouteObject } from "react-router-dom";
import { Playground } from "./Playground";
import { Login } from "./Login";
import { Chats } from "./Chats";
import { ChatThread } from "./ChatThread";
import { Metrics } from "./Metrics";
import { SignUp } from "./SignUp";

function RequireAuth({ children }: { children: ReactNode }) {
  if (!window.localStorage.getItem("access_token")) {
    // TODO: Person 1: replace this temporary check with real auth.
    return <Navigate to="/login" replace />;
  }

  return children;
}

export const routes: RouteObject[] = [
  {
    path: "/",
    element: <Playground />,
  },
  {
    path: "/login",
    element: <Login />,
  },
  {
    path: "/signup",
    element: <SignUp />,
  },
  {
    path: "chats",
    element: (
      <RequireAuth>
        <Chats />
      </RequireAuth>
    ),
  },
  {
    path: "chats/:username",
    element: (
      <RequireAuth>
        <ChatThread />
      </RequireAuth>
    ),
  },
  {
    path: "metrics",
    element: <Metrics />,
  },
];
