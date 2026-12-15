import { lineOf, readableText, splitPath } from "../../reviews";
import type { Finding } from "../../reviews";
import { ChevronRightIcon } from "../icons";
import { Button } from "../ui";
import { InlineText } from "./ReviewText";

/** "routes.py · line 52": the file's name and the line, as a finding names its place. */
export function placeOfFinding({ comment }: Finding): string {
  return `${readableText(splitPath(comment.path).name)} · ${lineOf(comment)}`;
}

/**
 * One finding of the verdict band: its number (the comment's card carries the same), where it is, its
 * first sentence, and the way to that comment. The text is the model's: parsed to text and inline
 * code only.
 */
export function FindingRow({
  finding,
  phone,
  onJump,
}: {
  finding: Finding;
  phone: boolean;
  onJump: (commentId: string) => void;
}) {
  const place = placeOfFinding(finding);
  const label = `Go to comment ${finding.number} on ${place}`;
  return (
    <li className="rc-finding">
      <span className="rc-num">{finding.number}</span>
      <div className="rc-finding-text">
        <span className="rc-finding-place" title={readableText(finding.comment.path)}>
          {place}
        </span>
        <span className="rc-finding-body">
          <InlineText text={finding.text} />
        </span>
      </div>
      {phone ? (
        <Button
          variant="ghost"
          size="lg"
          iconOnly
          icon={<ChevronRightIcon />}
          aria-label={label}
          onClick={() => onJump(finding.comment.comment_id)}
        />
      ) : (
        <Button
          variant="ghost"
          size="sm"
          aria-label={label}
          onClick={() => onJump(finding.comment.comment_id)}
        >
          Comment
          <ChevronRightIcon />
        </Button>
      )}
    </li>
  );
}
