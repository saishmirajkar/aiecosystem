import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useAuth } from "@/hooks/auth";
import { ME, mockFetch, renderApp } from "./utils";

function AuthConsumer() {
  const { user, loading, login, logout } = useAuth();
  if (loading) return <p>Checking session</p>;
  return (
    <div>
      <p>{user ? `Signed in: ${user.full_name}` : "Signed out"}</p>
      <button onClick={() => void login("admin@demo.example.com", "Test-Password123!")}>Log in</button>
      <button onClick={() => void logout()}>Log out</button>
    </div>
  );
}

describe("AuthProvider state transitions", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("updates mounted consumers on login, logout, and a second login", async () => {
    mockFetch({
      "GET /auth/session": () => ({ authenticated: false, user: null }),
      "POST /auth/login": () => ({ user: ME }),
      "POST /auth/logout": () => new Response(null, { status: 204 }),
    });
    renderApp(<AuthConsumer />);
    await screen.findByText("Signed out");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    await screen.findByText(`Signed in: ${ME.full_name}`);
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    await screen.findByText("Signed out");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    await waitFor(() => expect(screen.getByText(`Signed in: ${ME.full_name}`)).toBeInTheDocument());
  });

  it("restores the authenticated user when the page loads", async () => {
    mockFetch({ "GET /auth/session": () => ({ authenticated: true, user: ME }) });
    renderApp(<AuthConsumer />);
    await screen.findByText(`Signed in: ${ME.full_name}`);
  });
});
