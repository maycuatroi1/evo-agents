import { permanentRedirect } from "next/navigation";

// Moved into the Library.
export default function Page() {
  permanentRedirect("/library/dashboard");
}
