import { permanentRedirect } from "next/navigation";

// The sign-off is now on each thread (/create/<id>/approve); the threads list says which ones wait for it.
export default function Page() {
  permanentRedirect("/create");
}
