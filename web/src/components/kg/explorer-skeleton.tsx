import { Skeleton } from "@/components/ui/skeleton";

export function KgExplorerSkeleton() {
  return (
    <div className="flex flex-col gap-4 lg:h-[calc(100dvh-6.25rem)]">
      <div className="flex flex-col gap-3">
        <Skeleton className="h-7 w-56" />
        <Skeleton className="h-10 w-80" />
      </div>
      <Skeleton className="h-[62vh] w-full rounded-md lg:h-auto lg:flex-1" />
    </div>
  );
}
