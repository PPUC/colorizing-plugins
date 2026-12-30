#!/usr/bin/env python3
"""What the plugin store answers to an issue or a comment, and how it publishes a build.

Usage, in the repository's folder:
  store.py answer <event.json> <output folder>
  store.py publish <request.json> <folder with the builds> <output folder>

"answer" reads GitHub's event. Into the output folder go comment.md (what to answer), close.txt
(the reason to close the issue with), request.json (an approved release, to be built),
commit.txt (the commit message, when plugins/ changed) and unrelease.txt (tags of releases to
delete); each only when there is something to do.

"publish" takes the approved request and what the build jobs made of it,
<folder>/<platform>/<plugin id>/..., checks it, and writes packages/*.zip, plugins/index.json,
comment.md, close.txt, commit.txt and release.txt (the release's tag).

Environment: GH_TOKEN, to read GitHub's API; PERMISSION, what the one who acted may do in this
repository ("write" and "admin" are the review group); EDITOR_REF, the branch, tag or commit of
the editor the plugins are built with (default main).

Whatever comes from an issue, a plugin's repository or its build is only data here: nothing of
it is run, and what of it goes into a comment stands in a code block or passed a strict pattern.
"""

import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

PUBLISH = "Publish plugin"
WITHDRAW = "Withdraw plugin"
INDEX = pathlib.Path("plugins/index.json")
EDITOR = "PPUC/PPUC-Colorizing-DMD"
# The platforms the editor has packages for: plugin.cfg's name of the library -> ours.
PLATFORMS = {
    "windows.x64": "windows-x64",
    "linux.x64": "linux-x64",
    "linux.aarch64": "linux-aarch64",
    "macos.arm64": "macos-arm64",
}
RUNNERS = {
    "windows-x64": "windows-2025",
    "linux-x64": "ubuntu-24.04",
    "linux-aarch64": "ubuntu-24.04-arm",
    "macos-arm64": "macos-15",
}
# The plugins that come with the editor, and the editor itself on the plugin bus.
RESERVED = {"dmdutil", "pup", "colorizingdmd"}
MAX_PACKAGE = 200 * 1024 * 1024


class Refused(Exception):
    """Told to the author."""


def block(text, language="text"):
    longest = max([len(run) for run in re.findall("`+", text)] + [3])
    fence = "`" * (longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


# ---- GitHub ---------------------------------------------------------------------------------


def github(path, raw=False):
    """The answer to a GET of GitHub's API; None when there is no such thing."""
    request = urllib.request.Request("https://api.github.com" + path, headers={
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "colorizing-plugins"})
    if os.environ.get("GH_TOKEN"):
        request.add_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            body = answer.read()
    except urllib.error.HTTPError as error:
        if error.code in (404, 422):
            return None
        raise
    return body if raw else json.loads(body)


def commit_of(repository, ref):
    found = github(f"/repos/{repository}/commits/{urllib.parse.quote(ref, safe='')}")
    return found and found["sha"]


def file_of(repository, commit, path):
    found = github(f"/repos/{repository}/contents/{path}?ref={commit}", raw=True)
    return None if found is None else found.decode("utf-8", errors="replace")


# ---- plugin.cfg -----------------------------------------------------------------------------


def read_manifest(text):
    """plugin.cfg's sections, as the plugin host reads them."""
    sections = {}
    section = None
    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line or line[0] in ";#":
            continue
        header = re.fullmatch(r"\[([^\]]+)\]\s*(?:[;#].*)?", line)
        if header:
            section = sections.setdefault(header.group(1).strip(), {})
        elif "=" in line and section is not None:
            key, value = (part.strip() for part in line.split("=", 1))
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            section[key] = value
    return sections


def checked_manifest(text):
    """What the store needs of plugin.cfg."""
    sections = read_manifest(text)
    configuration = sections.get("configuration", {})
    result = {key: configuration.get(key, "")
              for key in ("id", "name", "description", "author", "version")}
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,39}", result["id"]):
        raise Refused("The `id` in `plugin.cfg` has to be 2 to 40 letters and digits, starting "
                      "with a letter.")
    if result["id"].lower() in RESERVED:
        raise Refused("A plugin of the editor itself has this `id`.")
    if not re.fullmatch(r"[0-9][0-9A-Za-z.-]{0,19}", result["version"]):
        raise Refused("The `version` in `plugin.cfg` has to start with a digit and have at most "
                      "20 letters, digits, dots and dashes.")
    for key, limit in (("name", 60), ("description", 400), ("author", 80)):
        value = result[key]
        if not value.strip() or len(value) > limit or not value.isprintable():
            raise Refused(f"`plugin.cfg` needs a `{key}` of at most {limit} characters.")
    libraries = {}
    for key, platform in PLATFORMS.items():
        library = sections.get("libraries", {}).get(key)
        if library is None:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,79}", library):
            raise Refused(f"The library named for `{key}` in `plugin.cfg` has to be a plain "
                          "file name.")
        libraries[platform] = library
    if not libraries:
        raise Refused("`plugin.cfg` names no library for a platform the editor has packages "
                      "for: " + ", ".join(f"`{key}`" for key in PLATFORMS) + ".")
    result["libraries"] = libraries
    return result


# ---- The index ------------------------------------------------------------------------------


def read_index():
    return json.loads(INDEX.read_text(encoding="utf-8"))


def write_index(index):
    index["plugins"].sort(key=lambda plugin: plugin["name"].lower())
    INDEX.write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def entry_of(index, plugin_id):
    return next((plugin for plugin in index["plugins"]
                 if plugin["id"].lower() == plugin_id.lower()), None)


# ---- Requests -------------------------------------------------------------------------------


def form_field(body, heading):
    """The answer under a heading of the issue form."""
    parts = re.split(r"^### +(.+?) *$", body.replace("\r\n", "\n"), flags=re.MULTILINE)
    for title, text in zip(parts[1::2], parts[2::2]):
        if title.lower() == heading.lower():
            text = text.strip()
            return "" if text == "_No response_" else text
    return ""


def checked_request(issue, index):
    """The release an issue asks for, as it is on GitHub now."""
    body = issue["body"] or ""
    name = re.sub(r"^https://github\.com/", "", form_field(body, "Repository"))
    name = re.sub(r"(\.git)?/?$", "", name)
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", name):
        raise Refused("Name the plugin's repository as `owner/name` under `Repository`.")
    tag = form_field(body, "Release tag")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/+-]{0,99}", tag) or ".." in tag:
        raise Refused("Name the release's tag, such as `v1.0.0`, under `Release tag`.")
    api = form_field(body, "Oldest editor API version")
    if not re.fullmatch(r"[1-9][0-9]{0,3}", api):
        raise Refused("Give the oldest editor API version the plugin works with, a number, "
                      "under `Oldest editor API version`.")
    repository = github(f"/repos/{name}")
    if not repository or repository["private"]:
        raise Refused("There is no such public repository.")
    name = repository["full_name"]
    commit = commit_of(name, "refs/tags/" + tag)
    if not commit:
        raise Refused(f"The repository has no tag `{tag}`.")
    manifest = file_of(name, commit, "plugin.cfg")
    if manifest is None:
        raise Refused("There is no `plugin.cfg` in the repository's top folder at this tag.")
    request = checked_manifest(manifest)
    if file_of(name, commit, "CMakeLists.txt") is None:
        raise Refused("There is no `CMakeLists.txt` in the repository's top folder at this tag.")
    license_found = github(f"/repos/{name}/license?ref={commit}")
    if not license_found:
        raise Refused("The repository has no license at this tag. Others may only use the "
                      "plugin with one.")
    known = entry_of(index, request["id"])
    if known and known["repositoryId"] != repository["id"]:
        raise Refused(f"There is a plugin with the id `{known['id']}` in the store, from another "
                      "repository.")
    if known and known["id"] != request["id"]:
        raise Refused(f"The plugin's id in the store is `{known['id']}`; keep it.")
    if known and known["commit"] == commit:
        raise Refused("The store has exactly this release already.")
    if known and known["version"] == request["version"]:
        raise Refused(f"The store has a version {known['version']} already. Raise the `version` "
                      "in `plugin.cfg` and tag the new release.")
    request.update({
        "repository": name,
        "repositoryId": repository["id"],
        "tag": tag,
        "commit": commit,
        "license": (license_found.get("license") or {}).get("spdx_id") or "NOASSERTION",
        "api": int(api),
        "submodules": file_of(name, commit, ".gitmodules") is not None,
    })
    return request, known


def review(issue, index):
    request, known = checked_request(issue, index)
    name, commit = request["repository"], request["commit"]
    source = f"https://github.com/{name}"
    parts = [f"A new plugin, `{request['id']}`." if not known else
             f"A new version of `{request['id']}`, in place of version {known['version']}.",
             block(f"{request['name']} {request['version']}\n{request['description']}\n\n"
                   f"Author:      {request['author']}\n"
                   f"License:     {request['license']}\n"
                   f"Repository:  {name}\n"
                   f"Tag:         {request['tag']}\n"
                   f"Commit:      {commit}\n"
                   f"Platforms:   {', '.join(request['libraries'])}\n"
                   f"Editor API:  {request['api']} or later"),
             f"- [The source of this release]({source}/tree/{commit})"]
    if known:
        parts[-1] += (f"\n- [What changed since version {known['version']}]"
                      f"({source}/compare/{known['commit']}...{commit})")
    if request["submodules"]:
        parts.append("The repository has submodules: their source is part of the plugin too.")
    owner = name.split("/")[0]
    if issue["user"]["login"].lower() != owner.lower():
        parts.append(f"The request does not come from the account `{owner}` that owns the "
                     "repository.")
    if known and known["publisherId"] != issue["user"]["id"]:
        parts.append(f"The plugin was first published by `{known['publisher']}`.")
    parts += ["**For the review group:** a plugin runs inside the editor with all rights of its "
              "user. Read the source, also what its build downloads. Whoever approves it "
              "comments:",
              block(f"/approve {commit[:12]}"),
              "The number stands for this commit: if the tag moves, there is a new one. The "
              "release is then built with the editor's current plugin API and put into the "
              "store. To turn it down, comment `/reject` and why."]
    return {"comment": "\n\n".join(parts)}


def editor_build():
    """The commits of the editor and the plugin SDK the plugins are built with, and the API."""
    editor = commit_of(EDITOR, os.environ.get("EDITOR_REF") or "main")
    header = editor and file_of(EDITOR, editor, "plugin-api/ColorizingDMDPlugin.h")
    workflow = editor and file_of(EDITOR, editor, ".github/workflows/qt-editor.yml")
    version = re.search(r"editor API for plugins, version (\d+)", header or "")
    sdk = re.search(r"^\s*VPINBALL_SHA: ([0-9a-f]{40})\s*$", workflow or "", re.MULTILINE)
    if not version or not sdk:
        raise RuntimeError("The editor's API version or its plugin SDK was not found.")
    return {"editorCommit": editor, "editorApi": int(version.group(1)),
            "sdkCommit": sdk.group(1)}


def approve(issue, index, code, reviewer):
    request, _ = checked_request(issue, index)
    if code != request["commit"][:12]:
        raise Refused("Not approved: this is not the number of the commit the tag has now. The "
                      "request was edited or the tag moved; look at it again.\n\n" +
                      block(f"/approve {request['commit'][:12]}"))
    request.update(editor_build())
    if request["api"] > request["editorApi"]:
        raise Refused(f"The plugin asks for editor API version {request['api']}, the editor has "
                      f"version {request['editorApi']}.")
    request.update({
        "issue": issue["number"],
        "publisher": issue["user"]["login"],
        "publisherId": issue["user"]["id"],
        "approvedBy": reviewer,
        "matrix": [{"platform": platform, "os": RUNNERS[platform]}
                   for platform in request["libraries"]],
    })
    return {"request": request,
            "comment": f"Approved by `{reviewer}`. Version {request['version']} is being built "
                       "for " + ", ".join(request["libraries"]) + "."}


def withdraw(issue, index, may_review):
    plugin_id = issue["title"][len(WITHDRAW):].lstrip(":").strip()
    known = entry_of(index, plugin_id)
    if not known:
        return {"comment": "There is no such plugin in the store.", "close": "not planned"}
    if known["publisherId"] != issue["user"]["id"] and not may_review:
        return {"comment": "Only who published a plugin first and the review group can withdraw "
                           "it.", "close": "not planned"}
    index["plugins"].remove(known)
    write_index(index)
    return {"comment": f"`{known['id']}` is no longer in the store. Who has installed it keeps "
                       "it.",
            "commit": f"Withdraw {known['id']}\n\nBy {issue['user']['login']}. "
                      f"Issue #{issue['number']}.",
            "unrelease": release_tag(known),
            "close": "completed"}


def answer(event, permission):
    issue = event["issue"]
    comment = event.get("comment")
    may_review = permission in ("admin", "write")
    if issue["state"] != "open" or "pull_request" in issue:
        return {}
    index = read_index()
    publishing = issue["title"].startswith(PUBLISH)
    try:
        if not comment:
            if publishing:
                return review(issue, index)
            if issue["title"].startswith(WITHDRAW) and event["action"] == "opened":
                return withdraw(issue, index, may_review)
            return {}
        command = comment["body"].strip().split("\n")[0].split()
        if not publishing or not command or command[0] not in ("/approve", "/reject"):
            return {}
        if not may_review:
            return {"comment": "Only the review group can do that."}
        if command[0] == "/reject":
            return {"close": "not planned"}
        return approve(issue, index, command[1] if len(command) == 2 else "",
                       comment["user"]["login"])
    except Refused as refused:
        return {"comment": str(refused)}


# ---- Publishing -----------------------------------------------------------------------------


def release_tag(plugin):
    return f"{plugin['id']}-{plugin['version']}"


def package(request, platform, builds, target):
    """The plugin's folder of a build as a zip; its entry in the index."""
    folder = builds / platform / request["id"]
    manifest = folder / "plugin.cfg"
    paths = sorted(folder.rglob("*")) if folder.is_dir() else []
    if any(path.is_symlink() for path in [folder, *paths]):
        raise Refused(f"The build for {platform} has links in the plugin's folder.")
    if not manifest.is_file():
        raise Refused(f"The build for {platform} made no folder `{request['id']}` with a "
                      "`plugin.cfg`.")
    built = checked_manifest(manifest.read_text(encoding="utf-8", errors="replace"))
    if any(built[key] != request[key] for key in ("id", "version", "libraries")):
        raise Refused(f"The `plugin.cfg` of the build for {platform} is not the approved one.")
    if not (folder / request["libraries"][platform]).is_file():
        raise Refused(f"The build for {platform} has no `{request['libraries'][platform]}`.")
    files = [path for path in paths if path.is_file()]
    if sum(path.stat().st_size for path in files) > MAX_PACKAGE:
        raise Refused(f"The build for {platform} is larger than {MAX_PACKAGE >> 20} MB.")
    name = f"{release_tag(request)}-{platform}.zip"
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target / name, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            inside = path.relative_to(folder.parent).as_posix()
            if not re.fullmatch(r"[A-Za-z0-9._ +/-]+", inside):
                raise Refused(f"The build for {platform} has a file whose name is not plain "
                              "ASCII.")
            entry = zipfile.ZipInfo(inside, (1980, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, path.read_bytes())
    data = (target / name).read_bytes()
    return {"file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def publish(request, builds, target):
    index = read_index()
    known = entry_of(index, request["id"])
    if known and known["repositoryId"] != request["repositoryId"]:
        return {"comment": "Not published: meanwhile another plugin took this id."}
    if known and known["commit"] == request["commit"]:
        return {"close": "completed"}
    try:
        packages = {platform: package(request, platform, builds, target)
                    for platform in request["libraries"]}
    except Refused as refused:
        return {"comment": f"Not published. {refused}"}
    if known:
        index["plugins"].remove(known)
    first = known or request
    index["plugins"].append({
        **{key: request[key] for key in
           ("id", "name", "description", "author", "version", "license", "repository",
            "repositoryId", "tag", "commit", "api", "editorCommit", "editorApi", "approvedBy")},
        "publisher": first["publisher"],
        "publisherId": first["publisherId"],
        "updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
        "release": release_tag(request),
        "packages": packages,
    })
    write_index(index)
    return {"comment": f"`{request['id']}` {request['version']} is in the store now.",
            "commit": f"Publish {request['id']} {request['version']}\n\n"
                      f"{request['repository']} at {request['commit']}, approved by "
                      f"{request['approvedBy']}. Issue #{request['issue']}.",
            "release": release_tag(request),
            "close": "completed"}


FILES = {"comment": "comment.md", "commit": "commit.txt", "close": "close.txt",
         "unrelease": "unrelease.txt", "release": "release.txt", "request": "request.json"}


def main():
    out = pathlib.Path(sys.argv[-1])
    out.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out / "packages", ignore_errors=True)
    source = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
    if sys.argv[1] == "answer":
        result = answer(source, os.environ.get("PERMISSION", ""))
    else:
        result = publish(source, pathlib.Path(sys.argv[3]), out / "packages")
    for key, name in FILES.items():
        (out / name).unlink(missing_ok=True)
        if key in result:
            value = result[key]
            (out / name).write_text((value if isinstance(value, str) else json.dumps(value))
                                    + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
