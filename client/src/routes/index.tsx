import { Navigate, RouteObject } from "react-router-dom";
import { Login } from "./Login";
import { Chats } from "./Chats";
import { ChatThread } from "./ChatThread";
import { Metrics } from "./Metrics";
import { NearbyUsers } from "./NearbyUsers";
import { SignUp } from "./SignUp";
import { RequireAuth } from "./RequireAuth";

export const routes: RouteObject[] = [
  {
    path: "/",
    element: <Navigate to="/chats" replace />,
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
    path: "users",
    element: (
      <RequireAuth>
        <NearbyUsers />
      </RequireAuth>
    ),
  },
  {
    path: "metrics",
    element: <Metrics />,
  },
];
