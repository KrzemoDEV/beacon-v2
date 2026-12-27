import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type { ReviewFile, ReviewPage } from "../../api/client";
import { AlertIcon, PlusIcon } from "../icons";
import { Button, Tag } from "../ui";
import { commentSide, commentsByLine, hasBidi, lineKey, liveFindings, parsePatch, readableText, type DiffLine } from "../../reviews";
import { CommentComposer, describeLine, type LineTarget } from "./CommentComposer";
import { FindingCard } from "./FindingCard";
import { ReviewComment } from "./ReviewComment";

const SIGN = { add: "+", del: "-", context: " ", hunk: "", note: "" } as const;

/** Keys of the comments that belong under a line: an unchanged line is on both sides. */
function keysOf(line: DiffLine): string[] {
  const keys: string[] = [];
  if (line.newNo !== null && line.kind !== "del") keys.push(lineKey("RIGHT", line.newNo));
  if (line.oldNo !== null && line.kind !== "add") keys.push(lineKey("LEFT", line.oldNo));
  return keys;
}

/**
 * One file's unified diff, line by line, as plain text that never wraps: the block scrolls sideways
 * inside its own box (a focusable region) and the page does not. A line GitHub accepts a comment
 * on has a button for a draft (a phone taps the line itself); open findings, drafts and submitted
 * comments sit under their line. `target` is a line to bring into view (`RIGHT:12`, from "Show in diff").
 */
export function DiffView({
  pullId,
  page,
  file,
  phone,
  target,
  visit,
}: {
  pullId: string;
  page: ReviewPage;
  file: ReviewFile;
  phone: boolean;
  target: string | null;
  visit: string;
}) {
  const [open, setOpen] = useState<LineTarget | null>(null);
  const origin = useRef<HTMLElement | null>(null);
  const lines = useMemo(() => parsePatch(file.patch ?? ""), [file.patch]);
  const byLine = commentsByLine(page.comments, file.path);
  const findings = liveFindings(page).filter((f) => f.file === file.path);
  const scroller = useRef<HTMLDivElement>(null);

  // "Show in diff" brings its line into view, again when asked again (`visit`: the findings are on the
  // same page); the line stays marked until another is chosen.
  useEffect(() => {
    if (!target) return;
    const rows = scroller.current?.querySelectorAll<HTMLElement>("[data-line-key]") ?? [];
    [...rows].find((row) => row.dataset.lineKey === target)?.scrollIntoView?.({ block: "center" });
  }, [target, file.path, visit]);

  function close() {
    setOpen(null);
    // The form is gone; the button that opened it is still on the page.
    origin.current?.focus();
  }

  function start(line: LineTarget, from: HTMLElement) {
    origin.current = from;
    setOpen(line);
  }

  return (
    // The diff is wider than its box: the box is a labelled, focusable region so the keyboard scrolls it.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div ref={scroller} className="rc-diff" role="region" aria-label={`Diff of ${readableText(file.path)}`} tabIndex={0}>
      <table>
        <caption className="visually-hidden">Changes in {readableText(file.path)}</caption>
        <tbody>
          {lines.map((line, index) => {
            if (line.kind === "hunk" || line.kind === "note") {
              return (
                <tr key={index} className="rc-line" data-kind={line.kind}>
                  <td colSpan={phone ? 2 : 4} className="rc-code">
                    <code>{readableText(line.text)}</code>
                  </td>
                </tr>
              );
            }
            const place = commentSide(line, file);
            const here = keysOf(line).flatMap((key) => byLine.get(key) ?? []);
            const found = findings.filter((f) => line.kind !== "del" && f.line === line.newNo);
            const key = place ? lineKey(place.side, place.no) : undefined;
            const writing = open && place && open.side === place.side && open.no === place.no ? open : null;
            const by = found.length > 0 ? "finding" : here.length > 0 ? "you" : undefined;
            const add =
              place &&
              (phone ? (
                // A phone's gutter is the line number, tapped as a whole.
                <button
                  type="button"
                  className="rc-number-button"
                  aria-label={`Comment on ${describeLine(place)}`}
                  onClick={(event) => start(place, event.currentTarget)}
                >
                  {line.newNo ?? line.oldNo}
                </button>
              ) : (
                <Button
                  variant="primary"
                  size="xs"
                  iconOnly
                  className="rc-add"
                  icon={<PlusIcon />}
                  aria-label={`Comment on ${describeLine(place)}`}
                  onClick={(event) => start(place, event.currentTarget)}
                />
              ));
            return (
              <Fragment key={index}>
                <tr
                  className="rc-line"
                  data-kind={line.kind}
                  data-by={by}
                  data-line-key={key}
                  data-target={key !== undefined && key === target ? true : undefined}
                >
                  {phone ? (
                    <td className="rc-no">{add ?? (line.newNo ?? line.oldNo)}</td>
                  ) : (
                    <>
                      <td className="rc-no">{line.oldNo}</td>
                      <td className="rc-no">{line.newNo}</td>
                      <td className="rc-act">{add}</td>
                    </>
                  )}
                  {/* A phone taps the line itself; the number's button is what a keyboard and a screen reader use. */}
                  <td
                    className="rc-code"
                    onClick={
                      phone && place
                        ? (event) =>
                            start(place, event.currentTarget.parentElement?.querySelector<HTMLElement>(".rc-number-button") ?? event.currentTarget)
                        : undefined
                    }
                  >
                    <code>
                      <span className="rc-sign" aria-hidden="true">
                        {SIGN[line.kind]}
                      </span>
                      {readableText(line.text)}
                    </code>
                    {hasBidi(line.text) && (
                      <Tag tone="waiting" icon={<AlertIcon />}>
                        bidirectional control characters
                      </Tag>
                    )}
                  </td>
                </tr>
                {place && (found.length > 0 || here.length > 0 || writing) && (
                  <tr className="rc-inline">
                    <td colSpan={phone ? 2 : 4}>
                      <div className="rc-inline-box">
                        {found.map((finding) => (
                          <FindingCard
                            key={finding.finding_id}
                            page={page}
                            finding={finding}
                            phone={phone}
                            level={3}
                            onGone={() => scroller.current?.focus()}
                          />
                        ))}
                        {here.map((comment) => (
                          <ReviewComment
                            key={comment.comment_id}
                            pullId={pullId}
                            comment={comment}
                            page={page}
                            phone={phone}
                            inDiff
                            onRemoved={() => scroller.current?.focus()}
                          />
                        ))}
                        {writing && (
                          <CommentComposer
                            pullId={pullId}
                            file={file}
                            target={place}
                            page={page}
                            phone={phone}
                            onClose={close}
                          />
                        )}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
