import { useEffect } from "react";
import { Navigate, Outlet } from "react-router-dom";
import { getAccessToken, getRefreshToken, getUsername } from "../lib/storage";
import { connect } from "../lib/ws";

// Guards every logged-in page and opens the shared WebSocket once.
export function RequireAuth() {
  const loggedIn = Boolean(getUsername() && getAccessToken() && getRefreshToken());
  useEffect(() => {
    if (loggedIn) connect();
  }, [loggedIn]);
  return loggedIn ? <Outlet /> : <Navigate to="/login" replace />;
}
