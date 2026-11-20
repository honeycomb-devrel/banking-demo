import { expect } from "chai";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { contextTag } from "../src/images";

describe("contextTag", () => {
  const context = (files: Record<string, string>) => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ctx-"));
    for (const [name, text] of Object.entries(files)) {
      fs.mkdirSync(path.dirname(path.join(dir, name)), { recursive: true });
      fs.writeFileSync(path.join(dir, name), text);
    }
    return dir;
  };
  const source = { "fakeco/model.py": "x = 1\n", "requirements.txt": "fastapi\n" };

  it("is the same for the same source, wherever it is, so an unchanged image keeps its pods", () => {
    expect(contextTag(context(source))).to.match(/^src-[0-9a-f]{16}$/).and.equal(contextTag(context(source)));
  });

  it("changes when a file's content, or only its name, changes", () => {
    const tag = contextTag(context(source));
    expect(contextTag(context({ ...source, "fakeco/model.py": "x = 2\n" }))).to.not.equal(tag);
    expect(contextTag(context({ "fakeco/models.py": "x = 1\n", "requirements.txt": "fastapi\n" }))).to.not.equal(tag);
  });

  it("ignores dependencies and caches, which are not the image's source", () => {
    expect(contextTag(context({ ...source, "node_modules/a/index.js": "1", "fakeco/__pycache__/model.pyc": "2" }))).to.equal(contextTag(context(source)));
  });
});
