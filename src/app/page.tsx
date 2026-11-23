import { AppShell } from "@/components/AppShell";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function Home() {
  const session = await currentSession();
  if (!session) {
    return (
      <main className="grid h-screen place-items-center">
        <a href="/api/auth/login" className="rounded-full bg-accent px-5 py-2 text-white">
          Sign in with your company account
        </a>
      </main>
    );
  }
  return (
    <AppShell login={session.login}>
      <h1 className="text-2xl font-semibold">Welcome</h1>
      <p className="mt-2 max-w-prose text-muted">Pick a step of the C.R.E.A.T.E flow in the sidebar to start a campaign.</p>
    </AppShell>
  );
}
