import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { Gate } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { ToastProvider } from "../components/Toast";
import { TEST_TOKEN } from "./server";

/** Renders the whole console at `path`, signed in as the test user unless `signedIn` is false. */
export function renderApp(path = "/", { signedIn = true } = {}) {
  if (signedIn) sessionStorage.setItem("intakeflow.devToken", TEST_TOKEN);
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <ToastProvider>
          <Gate />
        </ToastProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}
