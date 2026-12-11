import { Navigate, RouterProvider, createBrowserRouter } from "react-router-dom";
import { HomeLayout } from "./components/HomeLayout";
import { RequireAuth } from "./components/RequireAuth";
import ChatThread from "./pages/ChatThread";
import Chats from "./pages/Chats";
import Discover from "./pages/Discover";
import Login from "./pages/Login";
import SignUp from "./pages/SignUp";

const router = createBrowserRouter([
  { path: "/", element: <Navigate to="/chats" replace /> },
  { path: "/login", element: <Login /> },
  { path: "/signup", element: <SignUp /> },
  // The metrics dashboard is big and rarely opened on phones: load it on demand.
  { path: "/metrics", lazy: async () => ({ Component: (await import("./pages/Metrics")).default }) },
  {
    element: <RequireAuth />, // everything below needs a login
    children: [
      {
        element: <HomeLayout />,
        children: [
          { path: "/chats", element: <Chats /> },
          { path: "/discover", element: <Discover /> },
        ],
      },
      { path: "/chats/:username", element: <ChatThread /> },
    ],
  },
  { path: "*", element: <Navigate to="/chats" replace /> },
]);

export default function App() {
  return <RouterProvider router={router} />;
}
