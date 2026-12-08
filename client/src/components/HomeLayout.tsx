import { LogOut, MessagesSquare, Users } from "lucide-react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { getUsername, logout } from "../lib/storage";
import { disconnect } from "../lib/ws";
import { Avatar } from "./Avatar";
import "../styles/home.css";

const TABS = [
  { to: "/chats", label: "Chats", Icon: MessagesSquare, title: "Select a conversation", text: "Choose a chat to start messaging." },
  { to: "/discover", label: "Discover", Icon: Users, title: "Discover people", text: "Tap Chat next to anyone to start an encrypted conversation." },
];

// Shared frame for the Chats and Discover tabs: profile header, tabs, the
// tab's list (Outlet) and a welcome panel on wide screens.
export function HomeLayout() {
  const { pathname } = useLocation();
  const { Icon, title, text } = TABS.find((t) => t.to === pathname) ?? TABS[0];

  function signOut() {
    disconnect();
    logout();
  }

  return (
    <main className="chats-shell">
      <aside className="chats-sidebar">
        <header className="chats-header">
          <div className="chats-profile">
            <Avatar large />
            <h1>{getUsername()}</h1>
          </div>
          <button className="chats-icon-button" type="button" onClick={signOut} aria-label="Log out" title="Log out">
            <LogOut size={20} strokeWidth={1.6} aria-hidden="true" />
          </button>
        </header>

        <nav className="chats-tabs" aria-label="Main navigation">
          {TABS.map((t) => (
            <NavLink key={t.to} to={t.to} replace className={({ isActive }) => `chats-tab${isActive ? " is-active" : ""}`}>
              {t.label}
            </NavLink>
          ))}
        </nav>

        <section className="conversation-list">
          <Outlet />
        </section>
      </aside>

      <section className="chat-welcome">
        <div className="chat-welcome-content">
          <Icon size={76} strokeWidth={1.5} aria-hidden="true" />
          <h2>{title}</h2>
          <p>{text}</p>
        </div>
      </section>
    </main>
  );
}
