import { ReactNode } from "react";
import { Navigate } from "react-router-dom";
import {
  getAccessToken,
  getRefreshToken,
  getUsername,
} from "../lib/storage";

export function RequireAuth({
  children,
}: {
  children: ReactNode;
}) {
  if (
    !getUsername() ||
    !getAccessToken() ||
    !getRefreshToken()
  ) {
    return <Navigate to="/login" replace />;
  }

  return children;
}