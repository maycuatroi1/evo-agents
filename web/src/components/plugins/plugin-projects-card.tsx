"use client";

import { useQuery } from "@tanstack/react-query";
import { FolderGit2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { InlineError, type WriteFailure } from "@/components/feedback/notice";
import { notify } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { browserApi } from "@/lib/api/browser";
import type { Plugin } from "@/lib/plugin-queries";
import { projectsQuery } from "@/lib/queries";

import { useLimitPlugin, usePluginFailure } from "./data";

type Reach = "every" | "listed";

export function PluginProjectsCard({ plugin }: { plugin: Plugin }) {
  const t = useTranslations("plugins.limit");
  const id = useId();
  const { data: projects } = useQuery(projectsQuery(browserApi));
  const limit = useLimitPlugin();
  const failure = usePluginFailure();
  const held = plugin.limited_to ?? null;
  const [reach, setReach] = useState<Reach>(held === null ? "every" : "listed");
  const [picked, setPicked] = useState<string[]>(held ?? []);
  const [refused, setRefused] = useState<WriteFailure | null>(null);
  const names = [...new Set([...(projects ?? []).map((project) => project.name), ...picked])].sort();
  const wanted = reach === "every" ? null : picked;
  const same = JSON.stringify(wanted === null ? null : [...wanted].sort()) === JSON.stringify(held);
  const toggle = (name: string, on: boolean) => setPicked((now) => (on ? [...now, name] : now.filter((item) => item !== name)));

  const save = async () => {
    setRefused(null);
    try {
      await limit.mutateAsync({ name: plugin.name, projects: wanted });
      notify({ tone: "success", text: wanted === null ? t("savedEvery", { name: plugin.title }) : t("savedListed", { name: plugin.title, count: wanted.length }) });
    } catch (error) {
      setRefused(failure(error));
    }
  };

  return (
    <Card className="min-w-0" data-testid="plugin-projects">
      <CardHeader>
        <CardTitle>
          <h2 className="flex items-center gap-2">
            <FolderGit2 className="size-4 text-muted-foreground" aria-hidden="true" />
            {t("title")}
          </h2>
        </CardTitle>
        <CardDescription>{t("description")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <RadioGroup value={reach} onValueChange={(value) => setReach(value as Reach)} aria-label={t("title")} data-testid="plugin-projects-reach">
          {(["every", "listed"] as const).map((value) => (
            <Label key={value} htmlFor={`${id}-${value}`} className="flex cursor-pointer items-center gap-2 font-normal">
              <RadioGroupItem value={value} id={`${id}-${value}`} data-testid={`plugin-projects-${value}`} />
              {t(value)}
            </Label>
          ))}
        </RadioGroup>
        {reach === "listed" ? (
          <fieldset className="flex flex-col gap-2" data-testid="plugin-projects-list">
            <legend className="sr-only">{t("listed")}</legend>
            {names.map((name) => (
              <Label key={name} className="flex cursor-pointer items-center gap-2 font-normal">
                <input
                  type="checkbox"
                  className="size-4 accent-foreground"
                  checked={picked.includes(name)}
                  onChange={(event) => toggle(name, event.target.checked)}
                  data-project={name}
                />
                <span className="font-mono text-[13px]">{name}</span>
              </Label>
            ))}
            {picked.length === 0 ? <p className="text-xs text-fg-subtle">{t("pickOne")}</p> : null}
          </fieldset>
        ) : null}
        {refused ? <InlineError text={refused.text} detail={refused.detail} requestId={refused.requestId} /> : null}
        <div>
          <Button size="sm" onClick={save} disabled={same || limit.isPending || (wanted !== null && wanted.length === 0)} data-testid="plugin-projects-save">
            {limit.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
