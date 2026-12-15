import { useCallback } from "react";
import { useNavigate, useSearchParams, type To } from "react-router";
import { DESKTOP_FILTERS, PHONE_FILTERS, type CommentFilter } from "../../reviews";

/** The page's tabs: a desktop has Model summary, a phone has Criteria (the side column has no room there). */
export type ReviewTab = "comments" | "files" | "summary" | "criteria";

const DESKTOP_TABS: readonly ReviewTab[] = ["comments", "files", "summary"];
const PHONE_TABS: readonly ReviewTab[] = ["comments", "files", "criteria"];

/** Where the page is (see `useReviewParams`) and the ways to move it. */
export type ReviewParams = {
  tab: ReviewTab;
  tabs: readonly ReviewTab[];
  filter: CommentFilter;
  filters: readonly CommentFilter[];
  /** The file the Files tab shows (a path), or null for the first. */
  file: string | null;
  /** The line to bring into view in that file, as `RIGHT:12`. */
  line: string | null;
  tabTo: (tab: ReviewTab) => To;
  openTab: (tab: ReviewTab) => void;
  openComments: (show: CommentFilter | null) => void;
  setFilter: (filter: CommentFilter) => void;
  chooseFile: (path: string) => void;
  openInDiff: (path: string, lineKey?: string) => void;
};

/**
 * Where the page is, kept in the address (`?tab=files&file=src/app.py&line=RIGHT:12&show=model`): a
 * link to a file or to a filter, and a reload that keeps its place. A value that is not one of the
 * allowed ones (a stale link, a desktop link opened on a phone) falls back to the default.
 */
export function useReviewParams(phone: boolean): ReviewParams {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();

  const tabs = phone ? PHONE_TABS : DESKTOP_TABS;
  const rawTab = params.get("tab");
  const tab = tabs.find((t) => t === rawTab) ?? "comments";

  const filters: readonly CommentFilter[] = phone ? PHONE_FILTERS : DESKTOP_FILTERS;
  const fallback: CommentFilter = phone ? "drafts" : "all";
  const rawShow = params.get("show");
  const filter = filters.find((f) => f === rawShow) ?? fallback;

  const file = params.get("file");
  const line = params.get("line");

  /** The address of a tab, keeping what the other tabs remember. */
  const tabTo = useCallback(
    (next: ReviewTab): To => {
      const updated = new URLSearchParams(params);
      if (next === "comments") updated.delete("tab");
      else updated.set("tab", next);
      if (next !== "files") {
        updated.delete("file");
        updated.delete("line");
      }
      const search = updated.toString();
      return { search: search ? `?${search}` : "" };
    },
    [params],
  );

  const setFilter = useCallback(
    (next: CommentFilter) => {
      const updated = new URLSearchParams(params);
      if (next === fallback) updated.delete("show");
      else updated.set("show", next);
      setParams(updated, { replace: true });
    },
    [params, setParams, fallback],
  );

  /** Another file in the Files tab: the list is not navigation, so it replaces the entry. */
  const chooseFile = useCallback(
    (path: string) => {
      const updated = new URLSearchParams(params);
      updated.set("tab", "files");
      updated.set("file", path);
      updated.delete("line");
      setParams(updated, { replace: true });
    },
    [params, setParams],
  );

  /** "Show in diff" and "Open in diff": the Files tab at a file, and at a line when there is one. */
  const openInDiff = useCallback(
    (path: string, lineKey?: string) => {
      const updated = new URLSearchParams(params);
      updated.set("tab", "files");
      updated.set("file", path);
      if (lineKey) updated.set("line", lineKey);
      else updated.delete("line");
      void navigate({ search: `?${updated.toString()}` });
    },
    [params, navigate],
  );

  const openTab = useCallback((next: ReviewTab) => void navigate(tabTo(next)), [navigate, tabTo]);

  /** The Comments tab, on the filter `show` when given (a finding leads to a comment the current filter hides). */
  const openComments = useCallback(
    (show: CommentFilter | null) => {
      const updated = new URLSearchParams(params);
      for (const name of ["tab", "file", "line"]) updated.delete(name);
      if (show !== null) {
        if (show === fallback) updated.delete("show");
        else updated.set("show", show);
      }
      const search = updated.toString();
      void navigate({ search: search ? `?${search}` : "" }, { replace: true });
    },
    [params, navigate, fallback],
  );

  return { tab, tabs, filter, filters, file, line, tabTo, openTab, openComments, setFilter, chooseFile, openInDiff };
}

