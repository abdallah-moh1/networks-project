import { ReactNode } from "react";
import { Navigate } from "react-router-dom";

export function RequireAuth({ children }: { children: ReactNode }) {
  if (!window.localStorage.getItem("access_token")) {
    // TODO: Person 1: replace this temporary check with real auth.
    return <Navigate to="/login" replace />;
  }

  return children;
}
