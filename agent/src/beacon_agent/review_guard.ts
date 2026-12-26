// The OMP extension every review runs under (beacon_agent/actions/review.py). The code under
// review is untrusted and may tell the reviewer what to do, so this decides what the reviewer can
// reach: files of the snapshot, through read, grep and glob, and nothing else.
//
// OMP's tools take much more than a path in `path`: `;`, comma and space separated lists, line
// selectors, `~`, quoted names, URLs, internal URIs (`local://`, `ssh://`), archive members, SQL
// and jq queries. So this does not look for the bad forms. It accepts the few it understands,
// after resolving symlinks, and refuses the rest. Where OMP could read one text in two ways (a name
// or a name with lines, a name or a list) and both exist, it refuses too, so that what is checked
// here is what OMP opens.
import { appendFileSync, closeSync, lstatSync, openSync, readSync, realpathSync, statSync } from "node:fs";
import { dirname, isAbsolute, join, sep } from "node:path";

// What each tool may be called with. `i` and `_i` are the one-line intent OMP can ask models for.
const ARGUMENTS = new Map([
	["read", ["path", "i", "_i"]],
	["grep", ["path", "pattern", "case", "gitignore", "skip", "i", "_i"]],
	["glob", ["path", "hidden", "gitignore", "limit", "i", "_i"]],
]);

const OUTSIDE =
	"Only files inside the current directory are available for this review: plain relative paths, " +
	"without `..`, `~`, quotes, `#`, `%`, queries, URLs or other schemes.";
const NOT_FOUND =
	"No such file or directory in the snapshot. Give existing relative paths, separated by `;` for " +
	"grep and glob; read also takes lines, as in src/a.py:10-40.";
const NOT_TEXT = "Only text files can be read in this review.";
const BAD_CALL = "This call has a form this review does not allow. Use read, grep or glob with a path.";

// A line selector: `10`, `10-20`, `10+5`, `-30`, lists of those, with or without `raw`.
const LINES = String.raw`(?:L?\d+(?:(?:\.\.|[-+])(?:L?\d+)?)?|-\d+)`;
const SELECTOR = new RegExp(`:(?:raw(?::${LINES}(?:,${LINES})*)?|${LINES}(?:,${LINES})*(?::raw)?)$`, "i");
// Characters OMP strips, unescapes or turns into spaces before it opens a path: control
// characters, every space but the plain one, zero-width characters, double quotes, backslashes.
const REWRITTEN = /[\u0000-\u001f\u007f-\u00a0\u1680\u2000-\u200f\u2028-\u202f\u205f-\u2064\u3000\ufeff"\\]/;
const GLOB = /[*?[{]/;
// Files OMP does not read as text because of their name, whatever is in them. It runs ffprobe and
// ffmpeg on media (a text playlist named .mp4 can name other files and URLs), converts documents,
// opens archives and databases, and asks a disassembler. Only the name can keep it from that.
const NOT_READ_AS_TEXT = new RegExp(
	String.raw`\.(?:${[
		"mp4|m4v|mov|mkv|webm|avi|wmv|mpe?g|flv|3gp|m3u8?|pls",
		"mp3|wav|m4a|m4b|ogg|oga|ogv|opus|flac|aac|aiff?|aifc|wma|amr|mka|mid|midi",
		"pdf|docx?|pptx?|xlsx?|rtf|epub",
		"zip|jar|war|ear|apk|whl|ipa|xpi|vsix|nupkg|cbz|tar|tgz|tbz2?|txz|tzst|asar|rar|cbr|7z|iso|cab|cpio",
		"rpm|ar|a|lib|deb|lzh|lha|arj|gz|bz2|xz|zst|z|lzma",
		"sqlite3?|db3?|i64|idb|bndb|gpr",
	].join("|")})$`,
);

type Fields = Record<string, unknown>;
const isFields = (value: unknown): value is Fields =>
	typeof value === "object" && value !== null && !Array.isArray(value);

const withoutLines = (text: string) => text.replace(SELECTOR, "");
const split = (text: string, by: RegExp | string) => text.split(by).map(part => part.trim()).filter(Boolean);

function exists(path: string): boolean {
	try {
		lstatSync(path);
		return true;
	} catch {
		return false;
	}
}

/** Does `path` lead to a place inside `root`, once every symlink on the way is followed? For a
 *  path that does not exist, the part of it that does decides. */
function inside(root: string, path: string): boolean {
	let probe = isAbsolute(path) ? path : join(root, path);
	while (!exists(probe)) {
		if (dirname(probe) === probe) return false;
		probe = dirname(probe);
	}
	try {
		const real = realpathSync(probe);
		return real === root || real.startsWith(root + sep);
	} catch {
		return false; // a link to nowhere
	}
}

/** Could OMP take this text, or a piece it may split off it, for something other than a path
 *  below the current directory? `:` starts a scheme, a member of an archive or a table, `#` a
 *  fragment, `%` an encoded character, `?name=` a query. */
function suspicious(text: string): boolean {
	if (REWRITTEN.test(text) || /[:#%]|\?[^/]*=/.test(text)) return true;
	return [text, ...split(text, /[\s,;{}!]+/)].some(
		piece => /^~|^@[/~]|^www\./i.test(piece) || piece.split("/").includes(".."),
	);
}

/** The directory a glob starts from: the segments before the first one with a wildcard. */
function base(glob: string): string {
	if (!GLOB.test(glob)) return glob;
	const segments = glob.split("/");
	const fixed = segments.slice(0, segments.findIndex(segment => GLOB.test(segment)));
	return fixed.join("/") || (glob.startsWith("/") ? "/" : ".");
}

/** Is this a directory, or a file whose beginning is UTF-8 text? */
function readable(path: string): boolean {
	const stat = statSync(path);
	if (stat.isDirectory()) return true;
	// Folded as OMP folds it: `.mKv` with a Kelvin sign is `.mkv` then, which the flag `i` misses.
	if (!stat.isFile() || NOT_READ_AS_TEXT.test(path.toLowerCase())) return false;
	const file = openSync(path, "r");
	try {
		const head = Buffer.alloc(8192);
		const size = readSync(file, head, 0, head.length, 0);
		// `stream`: the end may cut a character in two.
		const text = new TextDecoder("utf-8", { fatal: true }).decode(head.subarray(0, size), { stream: true });
		return !/[\u0000-\u0008\u000e-\u001a\u001c-\u001f]/.test(text);
	} catch {
		return false; // not UTF-8
	} finally {
		closeSync(file);
	}
}

function refusePath(root: string, tool: string, text: string): string | undefined {
	const at = (path: string) => (isAbsolute(path) ? path : join(root, path));
	const path = withoutLines(text);
	// `!pattern` only leaves files out of a search.
	const excluded = tool !== "read" && path.startsWith("!") && !exists(at(path));
	const wanted = excluded ? path.slice(1) : path;
	if (suspicious(wanted)) return OUTSIDE;
	if (excluded) return wanted.startsWith("/") ? OUTSIDE : undefined;
	// A file really named `a.py:10`: OMP opens it before it reads `:10` as a line.
	if (path !== text && exists(at(text))) return OUTSIDE;
	if (exists(at(path))) {
		// `?` starts a query (jq, SQL), which OMP runs on the file named before it.
		if (path.includes("?") || !inside(root, path)) return OUTSIDE;
		return tool !== "read" || readable(realpathSync(at(path))) ? undefined : NOT_TEXT;
	}
	// OMP guesses at a name it cannot find: it splits it at commas and spaces and opens the pieces.
	const pieces = [path, ...split(path, /[\s,]+/)];
	if (!pieces.every(piece => inside(root, base(piece)))) return OUTSIDE;
	// A pattern to search in, where `?` is one character; it takes no lines.
	return tool !== "read" && GLOB.test(path) && path === text ? undefined : NOT_FOUND;
}

/** Why this tool call is refused, or undefined when it may run. */
export function refusal(root: string | undefined, tool: string, input: unknown): string | undefined {
	if (tool === "yield") return undefined;
	const known = ARGUMENTS.get(tool);
	if (!known || !root || !isFields(input)) return BAD_CALL;
	if (!Object.keys(input).every(key => known.includes(key))) return BAD_CALL;
	const given = input.path ?? "";
	if (typeof given !== "string") return BAD_CALL;
	const text = given.trim();
	// grep and glob search the current directory without a path.
	if (!text) return tool === "read" ? NOT_FOUND : undefined;
	// A file whose name holds a `;` would win over the list.
	const names = text.includes(";") ? [text, withoutLines(text)] : [];
	if (names.some(name => exists(isAbsolute(name) ? name : join(root, name)))) return OUTSIDE;
	const parts = split(text, ";");
	if (!parts.length) return NOT_FOUND;
	return parts.map(part => refusePath(root, tool, part)).find(Boolean);
}

/** What a provider calls this tool: each has its own place for the name. */
function toolName(tool: Fields): string {
	const holder = [tool, tool.function, tool.toolSpec].find(place => isFields(place) && place.name);
	return isFields(holder) ? String(holder.name) : "";
}

/** A request's tools without those of MCP servers. */
function withoutMcp(tools: unknown): unknown {
	if (!Array.isArray(tools)) return tools;
	return tools
		.filter(tool => !isFields(tool) || !/mcp_/i.test(toolName(tool)))
		.map(tool =>
			isFields(tool) && tool.functionDeclarations
				? { ...tool, functionDeclarations: withoutMcp(tool.functionDeclarations) }
				: tool,
		);
}

/** What is sent to the provider: no MCP tools, and through OpenRouter only to hosts that neither
 *  keep nor train on the code. */
export function outgoing(payload: unknown, provider: string | undefined): Fields {
	if (!isFields(payload)) throw new TypeError("not a request");
	// The variant that lets the provider search the web, with words taken from the code.
	if (/:online\b/i.test(String(payload.model ?? ""))) throw new TypeError("no web search");
	const sent: Fields = { ...payload };
	if (sent.tools) sent.tools = withoutMcp(sent.tools);
	for (const nested of ["toolConfig", "config"]) {
		const settings = sent[nested];
		if (isFields(settings) && settings.tools) sent[nested] = { ...settings, tools: withoutMcp(settings.tools) };
	}
	if (provider === "openrouter") {
		const routing = isFields(sent.provider) ? sent.provider : {};
		sent.provider = { ...routing, data_collection: "deny", zdr: true, require_parameters: true };
	}
	return sent;
}

type ToolCall = { toolName: string; input?: unknown };
type Request = { payload: unknown };
type Context = { model?: { provider?: string } };
// The part of OMP's extension API used here.
export type Host = {
	on(event: "tool_call", handler: (event: ToolCall) => { block: true; reason: string } | undefined): void;
	on(event: "before_provider_request", handler: (event: Request, ctx: Context) => Fields): void;
};

export default function guard(pi: Host) {
	const log = (event: string) => {
		try {
			appendFileSync(process.env.BEACON_REVIEW_LOG ?? "", `${event}\n`);
		} catch {
			// The counts are lost, the guard is not.
		}
	};
	let root: string | undefined;
	try {
		const given = process.env.BEACON_REVIEW_ROOT;
		if (given) root = realpathSync(given);
	} catch {
		// Without a root every call is refused.
	}
	pi.on("before_provider_request", (event, ctx) => {
		try {
			return outgoing(event.payload, ctx.model?.provider);
		} catch {
			return {}; // OMP would send the original after an error; the provider refuses this one
		}
	});
	pi.on("tool_call", event => {
		let reason: string | undefined;
		try {
			reason = refusal(root, event.toolName, event.input);
		} catch {
			reason = OUTSIDE;
		}
		if (event.toolName !== "yield") log(reason ? "blocked" : "allowed");
		return reason ? { block: true, reason } : undefined;
	});
	log("loaded");
}
