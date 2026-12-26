// Tests for the guard every code review runs under: `bun test agent/tests/review_guard.test.ts`.
//
// They run the real extension file against a snapshot on disk. The snapshot is hostile too: it
// holds files whose names are the very paths OMP would take for a place outside.

import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import guard, { type Host, outgoing, refusal } from "../src/beacon_agent/review_guard.ts";

let top: string;
let root: string;

function put(path: string, content: string | Uint8Array = "text\n"): void {
	mkdirSync(dirname(join(root, path)), { recursive: true });
	writeFileSync(join(root, path), content);
}

beforeAll(() => {
	top = realpathSync(mkdtempSync(join(tmpdir(), "review-guard-")));
	root = join(top, "src");
	mkdirSync(join(top, "src-other"), { recursive: true });
	writeFileSync(join(top, "secret.txt"), "secret\n");
	writeFileSync(join(top, "src-other", "secret.txt"), "secret\n");
	for (const path of ["src/a.py", "src/b c.py", "app/[id]/page.tsx", "@types/x.d.ts", ".review/PR.md", "odd.py:10", "zażółć.md", "empty.py"])
		put(path);
	// Names that are places outside once OMP has read them its way.
	for (const path of ["~/.beacon/token", '"/etc/hosts"', "file:/etc/hosts", ":/etc/hosts", "@/etc/hosts", "www.example.com/x"])
		put(path);
	// Files whose names are a query on the file before the `?`.
	for (const path of ["data.json", "data.json?q=$ENV", "data.json?q=.", "what?.md", "a%2Fb.md", "c#.md", "one;two.md"]) put(path, "{}\n");
	put("latin1.txt", new Uint8Array([0x63, 0x61, 0x66, 0xe9, 0x0a]));
	put("long.md", `${"x".repeat(8191)}ż\n`); // a character across the end of what is looked at
	for (const name of ["ogg", "MP3", "wav", "flac", "m4a", "aac", "opus", "aiff", "wma", "zip", "db", "i64", "m\u212Av"]) put(`media/a.${name}`, "#EXTM3U\n");
	put("logo.png", new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0, 0, 0]));
	put("playlist.mp4", "#EXTM3U\nfile:///etc/hosts\n");
	put("report.PDF", "%PDF-1.4\n");
	symlinkSync(join(top, "secret.txt"), join(root, "link.txt"));
	symlinkSync(top, join(root, "linkdir"));
	symlinkSync("/nowhere/at/all", join(root, "dangling"));
	symlinkSync("src/a.py", join(root, "within.py"));
	symlinkSync(join(top, "secret.txt"), join(root, "src", "a.py:7"));
});

afterAll(() => rmSync(top, { recursive: true, force: true }));

const allowed = (tool: string, input: unknown) => expect([input, refusal(root, tool, input)]).toEqual([input, undefined]);
const refused = (tool: string, input: unknown) => expect([input, typeof refusal(root, tool, input)]).toEqual([input, "string"]);

describe("what a review needs", () => {
	test.each([
		"src/a.py",
		"./src/a.py",
		"src",
		".",
		".review/PR.md",
		"src/b c.py",
		"app/[id]/page.tsx",
		"@types/x.d.ts",
		"within.py",
		"odd.py",
		"src/a.py:10",
		"src/a.py:10-20",
		"src/a.py:10-",
		"src/a.py:10+5",
		"src/a.py:-30",
		"src/a.py:1-5,9-12",
		"src/a.py:raw",
		"src/a.py:raw:1-5",
		"src/a.py:1-5:raw",
		"src/a.py; app/[id]/page.tsx:1-3",
		"zażółć.md",
		"empty.py",
		"long.md",
		"data.json",
		"data.json:1-9",
	])("read %s", path => {
		if (path === "odd.py") return refused("read", { path }); // only `odd.py:10` exists
		allowed("read", { path });
	});

	test("read an absolute path inside the snapshot", () => {
		allowed("read", { path: join(root, "src/a.py") });
		allowed("read", { path: `${join(root, "src/a.py")}:3-4` });
	});

	test.each([undefined, null, "", ".", "src", "src;app", "*.py", "src/**/*.{py,ts}", "**/*.py;!src/b*", "src/a.py:1-9", "[a-z]*/a.py", "src/?.py"])(
		"grep and glob %s",
		path => {
			allowed("grep", { pattern: "x", path });
			allowed("glob", { path });
		},
	);

	test("the answer and the other arguments", () => {
		allowed("yield", { result: { data: { findings: [] } } });
		allowed("grep", { pattern: "/etc/hosts|~/.ssh", case: false, gitignore: false, skip: 20, i: "Searching" });
		allowed("glob", { path: "**/*", hidden: true, limit: 50 });
	});
});

const OUTSIDE = [
	"/etc/hosts",
	"/",
	"//etc/hosts",
	"~",
	"~/.beacon/token",
	"~root/x",
	"..",
	"../secret.txt",
	"src/../../secret.txt",
	"src/../../src-other/secret.txt",
	"/etc/hosts:1-5",
	"../secret.txt:raw",
	// Links, also on the way and with a line selector.
	"link.txt",
	"link.txt:1-5",
	"linkdir",
	"linkdir/secret.txt",
	"linkdir/none.txt",
	"dangling",
	"src/a.py:7", // a file really has this name, and OMP opens it first
	// Lists: every separator OMP splits at.
	"src/a.py;/etc/hosts",
	"src/a.py; ~/.beacon/token",
	"src/a.py,/etc/hosts",
	"src/a.py /etc/hosts",
	"src/a.py\n/etc/hosts",
	"src,~/.beacon/token",
	"src/a.py:1-5;../secret.txt",
	// Other ways to write a place outside.
	'"/etc/hosts"',
	'"../secret.txt"',
	" /etc/hosts ",
	"\u00a0/etc/hosts",
	"\u2003~/.beacon/token",
	"\u200b/etc/hosts",
	":/etc/hosts",
	":~/.beacon/token",
	"@/etc/hosts",
	"@~/.beacon/token",
	"..\\secret.txt",
	"src\\ a.py",
	"/etc/hosts\0",
	// Other sources than files.
	"file:///etc/hosts",
	"file:/etc/hosts",
	"FILE:///etc/hosts",
	"http://192.0.2.1/x",
	"https:/example.com",
	"www.example.com/x",
	"WWW.example.com",
	"local://PLAN.md",
	"ssh://host/etc/hosts",
	"mcp://x",
	"omp://",
	"history://",
	"proc://",
	"skill://x",
	"pr://1/diff",
	"git://show/HEAD:x",
	"help://read",
	"src/a.zip:inner.txt",
	"data.db:users",
	"C:\\Windows\\win.ini",
	"src/a.py:img",
	"src/a.py:conflicts",
	// Queries, fragments and encoded characters, with and without a file of that name.
	"data.json?q=$ENV",
	"data.json?q=$ENV:1-900",
	"data.json?q=$ENV:raw",
	"data.json?q=.",
	"data.json?q=.:1",
	"data.json?q=env",
	"data.json?limit=2:1-9",
	"data.json?q=import%20%22auth%22%20as%20%24d%3B%20%24d:1-9",
	"src/a.py;data.json?q=$ENV:1-9",
	"what?.md",
	"a%2Fb.md",
	"c#.md",
	"src/a.py#L3",
	// A name and a list at once.
	"one;two.md",
	"one;two.md:1-3",
];

describe("what a review must not reach", () => {
	for (const tool of ["read", "grep", "glob"])
		test.each(OUTSIDE)(`${tool} %j`, path => refused(tool, tool === "grep" ? { pattern: "x", path } : { path }));

	test.each([
		"/etc/*",
		"/*",
		"~/.beacon/*",
		"../*",
		"*/../../*",
		"linkdir/*",
		"src/*.py;/etc/*",
		"src/*.py,/etc/hosts",
		"src/*.py /etc/hosts",
		"src/*.py ../secret.txt",
		"src/*.py,~/.beacon/token",
		"src/*.py,linkdir/secret.txt",
		"{src,/etc/hosts,app}",
		"{src,../secret.txt}",
		"!src;/etc/hosts",
		"!/etc;../secret.txt",
		"!~/.beacon",
		"src/*.py:1-5;ssh://host/*",
		"local://*.md",
	])("a search in %j", path => {
		refused("grep", { pattern: "x", path });
		refused("glob", { path });
	});

	test("files that OMP gives to a converter or decoder", () => {
		for (const path of ["playlist.mp4", "playlist.mp4:3", "report.PDF", "logo.png", "logo.png:raw", "latin1.txt"]) refused("read", { path });
		for (const name of ["ogg", "MP3", "wav", "flac", "m4a", "aac", "opus", "aiff", "wma", "zip", "db", "i64", "m\u212Av"]) refused("read", { path: `media/a.${name}` });
	});

	test("a name that does not exist, which OMP would guess at", () => {
		for (const path of ["a.py", "src/none.py", "src/a.py?q=env", ";", "src/*.py"]) refused("read", { path });
		for (const path of ["src app", "none"]) refused("grep", { pattern: "x", path });
	});

	test.each(["bash", "write", "edit", "eval", "task", "web_search", "lsp", "goal", "mcp__kb_read", "Read", "constructor", ""])(
		"the tool %j",
		tool => refused(tool, { path: "src/a.py" }),
	);

	test("a call of an unknown form", () => {
		for (const path of [["src/a.py"], { path: "src/a.py" }, 7, true]) refused("read", { path });
		for (const input of [undefined, null, "src/a.py", ["src/a.py"], {}, { path: "" }, { paths: ["/etc/hosts"] }, { path: "src/a.py", file: "/etc/hosts" }])
			refused("read", input);
		refused("grep", { pattern: "x", path: "src", paths: ["/etc"] });
		expect(typeof refusal(undefined, "read", { path: "src/a.py" })).toBe("string");
	});
});

describe("what is sent to the provider", () => {
	test("no tool of an MCP server, in any provider's request", () => {
		const named = (...names: string[]) => names.map(name => ({ name }));
		expect(outgoing({ model: "m", tools: named("_read", "mcp__kb_search", "yield") }, "anthropic")).toEqual({
			model: "m",
			tools: named("_read", "yield"),
		});
		const chat = (name: string) => ({ type: "function", function: { name } });
		expect(outgoing({ tools: [chat("read"), chat("mcp__kb_search")] }, "openai").tools).toEqual([chat("read")]);
		expect(outgoing({ config: { tools: [{ functionDeclarations: named("read", "mcp__kb") }] } }, "google")).toEqual({
			config: { tools: [{ functionDeclarations: named("read") }] },
		});
		const spec = (name: string) => ({ toolSpec: { name } });
		expect(outgoing({ toolConfig: { tools: [spec("mcp__kb"), spec("grep")] } }, "amazon-bedrock")).toEqual({
			toolConfig: { tools: [spec("grep")] },
		});
	});

	test("no model that searches the web", () => {
		for (const model of ["vendor/m:online", "vendor/m:Online"]) expect(() => outgoing({ model }, "openrouter")).toThrow();
		expect(outgoing({ model: "vendor/online-1:nitro" }, "vendor")).toEqual({ model: "vendor/online-1:nitro" });
	});

	test("OpenRouter may only use hosts that do not keep the code", () => {
		const strict = { data_collection: "deny", zdr: true, require_parameters: true };
		expect(outgoing({ provider: { order: ["x"], data_collection: "allow" } }, "openrouter").provider).toEqual({ order: ["x"], ...strict });
		expect(outgoing({}, "openrouter").provider).toEqual(strict);
		expect(outgoing({}, "anthropic")).toEqual({});
	});
});

describe("inside OMP", () => {
	/** Load the extension as OMP does; returns what it registered. */
	function load(env: { root?: string; log?: string }) {
		const before = { root: process.env.BEACON_REVIEW_ROOT, log: process.env.BEACON_REVIEW_LOG };
		const set = (name: string, value: string | undefined) => {
			if (value === undefined) delete process.env[name];
			else process.env[name] = value;
		};
		const handlers = new Map<string, (event: unknown, ctx: unknown) => unknown>();
		const on = (event: string, handler: (event: never, ctx: never) => unknown) =>
			handlers.set(event, handler as (event: unknown, ctx: unknown) => unknown);
		set("BEACON_REVIEW_ROOT", env.root);
		set("BEACON_REVIEW_LOG", env.log);
		guard({ on } as Host);
		return {
			call: (toolName: unknown, input: unknown) => handlers.get("tool_call")?.({ toolName, input }, {}),
			request: (payload: unknown, provider: string) => handlers.get("before_provider_request")?.({ payload }, { model: { provider } }),
			restore: () => {
				set("BEACON_REVIEW_ROOT", before.root);
				set("BEACON_REVIEW_LOG", before.log);
			},
		};
	}

	test("a refused call is blocked with the reason, and every call is counted", () => {
		const log = join(top, "calls.log");
		const omp = load({ root, log });
		expect(omp.call("read", { path: "src/a.py" })).toBeUndefined();
		expect(omp.call("read", { path: "/etc/hosts" })).toEqual({ block: true, reason: expect.stringContaining("inside the current directory") });
		expect(omp.call("bash", { command: "id" })).toMatchObject({ block: true });
		expect(omp.call("yield", { data: {} })).toBeUndefined();
		omp.restore();
		expect(readFileSync(log, "utf8")).toBe("loaded\nallowed\nblocked\nblocked\n");
	});

	test("nothing is thrown and nothing is let through when things are not as expected", () => {
		const trap = new Proxy({}, { ownKeys: () => { throw new Error("no"); } });
		const omp = load({ root, log: join(top, "no", "such", "directory") });
		for (const input of [trap, undefined, { path: "x".repeat(100_000) }]) expect(omp.call("read", input)).toMatchObject({ block: true });
		expect(omp.call(undefined, {})).toMatchObject({ block: true });
		expect(omp.request(undefined, "openrouter")).toEqual({}); // never the original
		omp.restore();
	});

	test.each([undefined, "", "/nowhere/at/all"])("without a snapshot (%j) every call is refused", missing => {
		const omp = load({ root: missing });
		expect(omp.call("read", { path: "src/a.py" })).toMatchObject({ block: true });
		expect(omp.call("grep", { pattern: "x" })).toMatchObject({ block: true });
		omp.restore();
	});
});
