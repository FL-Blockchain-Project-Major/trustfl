import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { usePathname } from "next/navigation";
import { SessionBar } from "../components/session-bar";
import { navigate } from "../libs/navigate";

jest.mock("next/navigation", () => ({ usePathname: jest.fn() }));
jest.mock("../libs/navigate", () => ({ navigate: jest.fn() }));

describe("SessionBar", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    (navigate as jest.Mock).mockReset();
    (usePathname as jest.Mock).mockReturnValue("/rounds");
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it("is not shown on the login page", () => {
    (usePathname as jest.Mock).mockReturnValue("/login");
    render(<SessionBar />);
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("is shown on signed-in pages", () => {
    render(<SessionBar />);
    expect(screen.getByRole("button", { name: "Sign out" })).toBeEnabled();
  });

  it("ends the session with DELETE and then goes to /login", async () => {
    global.fetch = jest.fn(async () => ({ ok: true, status: 200 })) as unknown as typeof fetch;
    render(<SessionBar />);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/login"));
    expect(global.fetch).toHaveBeenCalledWith("/api/dashboard/session", { method: "DELETE" });
  });

  it("stays on the page and says so when the server refuses", async () => {
    global.fetch = jest.fn(async () => ({ ok: false, status: 500 })) as unknown as typeof fetch;
    render(<SessionBar />);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign out failed");
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeEnabled();
  });

  it("stays on the page when the network fails", async () => {
    global.fetch = jest.fn(async () => {
      throw new Error("offline");
    }) as unknown as typeof fetch;
    render(<SessionBar />);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
  });
});
