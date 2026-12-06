"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { browserApi } from "@/lib/api/browser";
import { chatComposeHref, chatKeys, openDirectChat } from "@/lib/chat-keys";
import { featureOn, featuresQuery } from "@/lib/hub-settings";
import { whoamiQuery } from "@/lib/queries";

export function useWriterProjects(): string[] | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  if (!data) return null;
  return data.grants.filter((grant) => grant.role === "writer" || grant.role === "admin").map((grant) => grant.project);
}

export function useCanChat(project: string): boolean {
  const projects = useWriterProjects();
  const { data: features } = useQuery(featuresQuery(browserApi));
  return featureOn(features, "chats") && !!projects?.includes(project);
}

export type DirectChat = {
  open: (handle: string) => void;
  opening: string | null;
};

export function useDirectChat({ onError }: { onError: (error: unknown, handle: string) => void }): DirectChat {
  const queryClient = useQueryClient();
  const router = useRouter();
  const mutation = useMutation({
    mutationFn: (handle: string) => openDirectChat(browserApi(), handle),
    onSuccess: (chat) => {
      queryClient.setQueryData(chatKeys.one(chat.id), chat);
      void queryClient.invalidateQueries({ queryKey: chatKeys.list });
      router.push(chatComposeHref(chat.id));
    },
    onError: (error, handle) => onError(error, handle),
  });
  return {
    open: (handle) => {
      if (!mutation.isPending) mutation.mutate(handle);
    },
    opening: mutation.isPending ? (mutation.variables ?? null) : null,
  };
}
