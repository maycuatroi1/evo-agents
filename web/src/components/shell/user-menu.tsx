"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, ChevronsUpDown, FlaskConical, Keyboard, Languages, Loader2, LogOut, Monitor, Moon, ShieldCheck, Sun, TriangleAlert } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useTheme } from "next-themes";
import { useRef, useState } from "react";

import { useSandboxFlag } from "@/components/data/sandbox";
import { useVisibilityName } from "@/components/data/visibility";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem, useSidebar } from "@/components/ui/sidebar";
import { LOCALES } from "@/i18n/locales";
import { browserApi } from "@/lib/api/browser";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { isApiError } from "@/lib/api/errors";
import { LOCALE_COOKIE, LOGIN_PATH } from "@/lib/config";
import { featureOn, featuresQuery } from "@/lib/hub-settings";
import { projectsQuery, whoamiQuery } from "@/lib/queries";
import { initials } from "@/lib/utils";

import { HUB_NAV } from "./nav";
import { SWITCH_CLASS, useSelectedProject } from "./project-switcher";
import { roleLabelKey } from "./role-badge";
import { ShortcutKeys, useOpenShortcuts } from "./shortcuts";

const AUTONOMY_HREF = "/settings/autonomy" as Route;
const NOTIFICATIONS_HREF = "/settings/notifications" as Route;

const YEAR = 60 * 60 * 24 * 365;

async function signOut(): Promise<void> {
  const api = browserApi();
  const { csrf, header } = await call(api.GET("/v1/auth/web/csrf"));
  await call(api.POST("/v1/auth/web/logout", { headers: { [header]: csrf } }));
}

async function putShowSandbox(api: ApiClient, show: boolean): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.PUT("/v1/me/sandbox", { body: { show }, headers }));
}

async function putProjectSandbox(api: ApiClient, project: string, sandboxed: boolean): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.PUT("/v1/projects/{project}/sandbox", { params: { path: { project } }, body: { sandboxed }, headers }));
}

function useShowSandbox() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (show: boolean) => putShowSandbox(browserApi(), show),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: () => queryClient.invalidateQueries(),
  });
}

export function UserMenu() {
  const t = useTranslations("userMenu");
  const tNav = useTranslations("nav");
  const { data: features } = useQuery(featuresQuery(browserApi));
  const tRoles = useTranslations("roles");
  const levelName = useVisibilityName();
  const tLocales = useTranslations("locales");
  const locale = useLocale();
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const { isMobile } = useSidebar();
  const project = useSelectedProject();
  const { data: me } = useQuery(whoamiQuery(browserApi));
  const { data: projects } = useQuery(projectsQuery(browserApi));
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const openShortcuts = useOpenShortcuts();
  const showSandbox = useShowSandbox();
  const tSandbox = useTranslations("sandbox");
  const projectFlag = useSandboxFlag((sandboxed) => putProjectSandbox(browserApi(), project ?? "", sandboxed));
  const trigger = useRef<HTMLButtonElement>(null);
  // Set while Keyboard shortcuts opens its dialog, so the closing menu leaves focus to the dialog.
  const toDialog = useRef(false);

  if (!me) return null;
  const current = projects?.find((p) => p.name === project) ?? null;

  const logout = async () => {
    setPending(true);
    setFailed(false);
    try {
      await signOut();
      window.location.assign(LOGIN_PATH);
    } catch (error) {
      if (isApiError(error) && error.kind === "unauthorized") {
        window.location.assign(LOGIN_PATH);
        return;
      }
      setFailed(true);
      setPending(false);
    }
  };

  const changeLocale = (next: string) => {
    const secure = window.location.protocol === "https:" ? "; secure" : "";
    document.cookie = `${LOCALE_COOKIE}=${next}; path=/; max-age=${YEAR}; samesite=lax${secure}`;
    router.refresh();
  };

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton
              ref={trigger}
              size="lg"
              data-testid="user-menu"
              aria-label={t("trigger", { login: me.login })}
              className={SWITCH_CLASS}
            >
              <Avatar className="size-7">
                <AvatarFallback className="text-[11px] font-semibold">{initials(me.login)}</AvatarFallback>
              </Avatar>
              <span className="grid min-w-0 flex-1 text-left group-data-[collapsible=icon]:hidden">
                <span className="truncate text-[13px] leading-[18px] font-semibold text-foreground">{me.login}</span>
                <span className="truncate text-xs leading-4 font-normal text-fg-subtle">
                  {me.admin ? t("hubAdmin") : t("member")}
                </span>
              </span>
              <ChevronsUpDown className="ml-auto text-fg-subtle group-data-[collapsible=icon]:hidden" aria-hidden="true" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            className="w-(--radix-dropdown-menu-trigger-width) min-w-64 rounded-md"
            side={isMobile ? "top" : "right"}
            align="end"
            sideOffset={4}
            onCloseAutoFocus={(event) => {
              if (!toDialog.current) return;
              toDialog.current = false;
              event.preventDefault(); // the dialog holds focus, and gives it back to the menu's button when it closes
            }}
            data-testid="user-menu-content"
          >
            <DropdownMenuLabel className="flex flex-col gap-1 py-2 font-normal">
              <span className="truncate text-sm font-semibold" data-testid="user-login">
                {me.login}
              </span>
              <span className="text-xs text-muted-foreground" data-testid="user-role">
                {me.admin ? t("hubAdmin") : t("member")}
              </span>
              <span className="text-xs text-muted-foreground">{t("grants", { count: me.grants.length })}</span>
              {current ? (
                <span className="text-xs text-muted-foreground" data-testid="user-project-role">
                  {current.role
                    ? t("projectRole", {
                        project: current.name,
                        role: tRoles(roleLabelKey(current.role)),
                        level: current.max_level ? levelName(current.max_level) : "-",
                      })
                    : t("projectRoleNone", { project: current.name })}
                </span>
              ) : null}
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuGroup data-testid="user-menu-pages">
              {HUB_NAV.filter((item) => item.place === "avatar" && featureOn(features, item.feature)).map((item) => (
                <DropdownMenuItem key={item.label} asChild data-testid={`user-menu-${item.label}`}>
                  <Link href={item.href}>
                    <item.icon aria-hidden="true" />
                    {tNav(item.label)}
                  </Link>
                </DropdownMenuItem>
              ))}
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuSub>
                <DropdownMenuSubTrigger>
                  <Sun aria-hidden="true" />
                  {t("theme")}
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent>
                  <DropdownMenuRadioGroup value={theme ?? "system"} onValueChange={setTheme}>
                    <DropdownMenuRadioItem value="light">
                      <Sun aria-hidden="true" />
                      {t("themeLight")}
                    </DropdownMenuRadioItem>
                    <DropdownMenuRadioItem value="dark">
                      <Moon aria-hidden="true" />
                      {t("themeDark")}
                    </DropdownMenuRadioItem>
                    <DropdownMenuRadioItem value="system">
                      <Monitor aria-hidden="true" />
                      {t("themeSystem")}
                    </DropdownMenuRadioItem>
                  </DropdownMenuRadioGroup>
                </DropdownMenuSubContent>
              </DropdownMenuSub>
              <DropdownMenuSub>
                <DropdownMenuSubTrigger>
                  <Languages aria-hidden="true" />
                  {t("language")}
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent>
                  <DropdownMenuRadioGroup value={locale} onValueChange={changeLocale}>
                    {LOCALES.map((code) => (
                      <DropdownMenuRadioItem key={code} value={code} lang={code}>
                        {tLocales(code)}
                      </DropdownMenuRadioItem>
                    ))}
                  </DropdownMenuRadioGroup>
                </DropdownMenuSubContent>
              </DropdownMenuSub>
              <DropdownMenuCheckboxItem
                checked={showSandbox.isPending ? showSandbox.variables : me.show_sandbox}
                disabled={showSandbox.isPending}
                onSelect={(event) => event.preventDefault()}
                onCheckedChange={(checked) => showSandbox.mutate(checked === true)}
                data-testid="user-menu-show-sandbox"
              >
                <FlaskConical aria-hidden="true" />
                {t("showSandbox")}
              </DropdownMenuCheckboxItem>
              {me.admin && current ? (
                <DropdownMenuItem
                  disabled={projectFlag.isPending}
                  onSelect={() => projectFlag.mutate(!current.sandboxed_at)}
                  data-testid="user-menu-project-sandbox"
                >
                  <FlaskConical aria-hidden="true" />
                  {current.sandboxed_at
                    ? tSandbox("unmarkProject", { project: current.name })
                    : tSandbox("markProject", { project: current.name })}
                </DropdownMenuItem>
              ) : null}
              <DropdownMenuItem asChild data-testid="user-menu-notifications">
                <Link href={NOTIFICATIONS_HREF}>
                  <BellRing aria-hidden="true" />
                  {t("notifications")}
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem asChild data-testid="user-menu-autonomy">
                <Link href={AUTONOMY_HREF}>
                  <ShieldCheck aria-hidden="true" />
                  {t("autonomy")}
                </Link>
              </DropdownMenuItem>
              {openShortcuts ? (
                <DropdownMenuItem
                  onSelect={() => {
                    toDialog.current = true;
                    openShortcuts(trigger.current);
                  }}
                  data-testid="user-menu-shortcuts"
                >
                  <Keyboard aria-hidden="true" />
                  {t("shortcuts")}
                  <ShortcutKeys id="help" className="ml-auto" />
                </DropdownMenuItem>
              ) : null}
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              data-testid="logout"
              disabled={pending}
              onSelect={(event) => {
                event.preventDefault(); // keep the menu open to show progress or failure
                void logout();
              }}
            >
              {pending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <LogOut aria-hidden="true" />}
              {pending ? t("loggingOut") : t("logout")}
            </DropdownMenuItem>
            {failed ? (
              <p role="alert" className="flex items-start gap-2 px-2 py-1.5 text-xs text-danger">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                {t("logoutFailed")}
              </p>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
