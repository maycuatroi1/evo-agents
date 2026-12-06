// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { chatMentionMarks, splitSecrets } from "@/lib/mention-marks";
import { renderVi } from "@/test/render";

import { SafeMarkdown } from "./markdown";

const marks = chatMentionMarks({ agents: [{ handle: "reviewer", name: "Reviewer" }], people: [{ login: "northwind" }] });

describe("chat_secret references in a chat message", () => {
  it("cuts the text at each [secret:NAME] of a chat message's secret", () => {
    expect(splitSecrets("deploy with [secret:chat-7-42-1], not [secret:other]")).toEqual(["deploy with ", { secret: "chat-7-42-1" }, ", not [secret:other]"]);
    expect(splitSecrets("no reference")).toEqual(["no reference"]);
  });

  it("shows each reference as a chip of its name, beside the mentions, and leaves one in code as written", () => {
    renderVi(<SafeMarkdown mentions={marks}>{"@reviewer the password is [secret:chat-7-42-1] and `[secret:chat-7-42-2]`"}</SafeMarkdown>);
    const chips = screen.getAllByTestId("message-secret");
    expect(chips.map((chip) => chip.textContent)).toEqual(["chat-7-42-1"]);
    expect(chips[0].getAttribute("data-secret")).toBe("chat-7-42-1");
    expect(screen.getByTestId("message-mention").textContent).toBe("Reviewer");
    expect(screen.getByTestId("memory-markdown").textContent).toContain("[secret:chat-7-42-2]");
  });

  it("shows a reference in a chat that names no member", () => {
    renderVi(<SafeMarkdown mentions={[]}>{"[secret:chat-7-42-1]"}</SafeMarkdown>);
    expect(screen.getByTestId("message-secret").textContent).toBe("chat-7-42-1");
  });
});
