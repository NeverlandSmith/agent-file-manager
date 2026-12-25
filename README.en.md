# Agent File Manager

[简体中文](README.md) · [Sample configuration](examples/config.example.json) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Organize downloaded models, drawings and documents by project on macOS. Keep the old filenames as links to the same original. Undo a batch if you change your mind.

**macOS · Python 3.9+ · Standard library only · Local file operations · v0.2.0 preview**

## Ask your assistant to organize Downloads

Open the extracted folder in an assistant that can access your Mac and run Python. Give it the whole folder and this request.

> Read SKILL.md and organize my Downloads by project. Use my own project names, archive under Documents in dated topic folders, check for identical files even if renamed, and keep links with the original names. Go ahead with clear matches and leave uncertain files in place.

For a read-only review, say “Preview only. Do not move anything.” To undo, give the assistant the batch ID from its report and ask it to check and undo that batch.

The [skill](SKILL.md) guides the assistant through project identification, a reviewed local plan, execution and verification. It can work without a saved rule list. The assistant can use authorized context, while the local tool compares bytes and creates reversible links. It processes standalone files at the top level of Downloads. Copies in recovery still take up space. Your assistant’s data handling policy applies to names, paths and any project context it sees.

Reading the instructions alone does not start a job. Daily AI review requires a scheduling-capable assistant and your permission. Avoid running two organizers on the same folder.

## Optional local panel in the full source distribution

![Local settings, editable project rules and folder preview](docs/panel.png)

Extract the complete project. The panel uses the system browser, a temporary loopback address and Chinese labels. It requires Python 3.9+ with no third-party packages.

- Double-click **试用演示.command** to try the panel with temporary sample data. Scheduling and Trash operations are disabled in the demo.
- Open **Agent File Manager.command** to configure your own folders. Save rules, review destinations, then confirm the plan. Keep the terminal open. The power button stops the local service. Keep the session URL private.
- Double-click **install.command** to install or upgrade for the current user. Open the launcher in your home Applications folder or run `~/.local/bin/afm ui`. Use `~/.local/bin/afm doctor` to verify or `~/.local/bin/afm uninstall` to remove the program and keep your data.

You can pick Downloads, Desktop or another source. Each profile has one incoming folder. The default layout is `{project}/{category}/{date} {topic}`. Choose a preset or edit `layout` and `date_format` in the panel. Existing archives are not reorganized when you edit the template.

The **磁盘空间** tab and `space` command report logical sizes. Only verified duplicate copies older than the retention period (30 days by default) qualify for manual transfer to Trash. Trashed files still consume space. Restore them to their exact paths before undo. Emptying Trash prevents a complete undo of the affected batch and may block earlier batches.

The **每日任务** tab is opt-in after installation. Use `~/.local/bin/afm schedule-on --at 09:00` for preview-only scheduling. Disable with `~/.local/bin/afm schedule-off`. Explicit apply mode checks the approved policy and pauses on changes. It never cleans the recovery area. Avoid running two organizers on the same directory.

## Try a disposable example

From the repository root, run this command. The demo creates five fictional files in a temporary directory. The STEP sample contains plain text. It previews and applies a plan, verifies a second scan finds zero actions, checks and performs undo, verifies original file identities and bytes, then cleans up the demo.

```sh
python3 -B examples/demo.py --undo
```

To explore the offline HTML index, run it again without `--undo`. Search for `renamed.bin`. It and `海风样机.step` point to the same archived model. A third download reuses an original in a delivery directory. An unclassified file stays in place. Run the printed undo command when finished.

**Editing a link edits the original.** Duplicate downloads and superseded files still use storage in the recovery directory. Older links may depend on them. Keep independent backups and preserve the recovery area.

## Use your own rules

Start with a small test directory. Use separate, trusted download, archive and recovery directories on one local volume. The interface and generated indexes currently use Chinese. Run commands from the repository root.

```sh
python3 -B -m agent_file_manager init
python3 -B -m agent_file_manager plan
```

1. The wizard asks for download, archive and recovery directories. Press Return for each default. For a rule, enter a glob such as `*Ocean*`, a project such as `01 Ocean`, category `01 Design` and topic `Housing`. Leave the next glob blank to finish. The wizard writes only the config file. The default minimum file age is 180 seconds.
2. Inspect the proposed moves and skipped files. Running without a command is also read-only. Unmatched and ambiguous files stay in place by default.
3. Run the exact `apply --config … --confirm …` command from the preview only after review. A changed plan, input identity, contents, effective policy or index invalidates the review. Run `plan` again to inspect any changes.
4. Keep the batch ID. Repeat the preview to verify there are no more moves. Find the offline HTML index and CSV ledger in the archive root.

The default configuration is `~/.config/agent-file-manager/config.json`. Use `init --defaults` for an empty rule list if `~/Downloads` exists. Every command accepts `--config PATH`. Existing configuration files are never overwritten by the wizard.

### Check and undo

Replace the example ID with your own. Undo newer batches first. Stop on any conflict and keep all files.

```sh
python3 -B -m agent_file_manager check --batch 2026-12-25_103500_123456
python3 -B -m agent_file_manager undo --batch 2026-12-25_103500_123456
```

After an interruption, run `python3 -B -m agent_file_manager pending`. For each pending batch, use `recover-check --batch ID` with the original configuration. If the check passes, `recover --batch ID` rolls back an interrupted apply or completes an interrupted undo. Recheck with `pending`. Never discard the logs, even if a check fails. Power loss, media failure and cloud conflicts can require manual recovery.

## What gets organized

- Only standalone files directly inside the incoming directory are eligible. The default hierarchy is archive root / numbered project / numbered category / `YYMMDD topic`. Dates use creation time if available, otherwise modification time, in UTC+8.
- Rules use case-insensitive filename globs. Directory names for project and category begin with two digits and a space. Keep `archive_unmatched` false to leave unmatched or ambiguous files in place. Explicitly enabling it moves them into the review area.
- Within a classification, candidates are checked by size, SHA-256 and byte comparison, regardless of filename or extension. The tool can reuse a previously indexed file or an identical file under a trusted `originals` directory. Cross-category matches require review.
- Version numbers only suggest relationships. Retiring an older revision requires a configured project, category, exact older and final hashes, a reason and a uniquely verified final file. There is no CAD dependency analysis.
- Nested download directories, incomplete or busy files, hard links and cloud placeholders are skipped. Do not organize live engineering dependencies. Moving an original breaks dependent links.
- Use `scan`, `plan --json` and `apply --confirm ID --json` for scripting. No background job is installed. The fixed-rule CLI and panel can run offline without an AI account. Cloud storage providers may sync directories you choose.

[MIT license](LICENSE) · [Reporting problems](SECURITY.md) · [Configuration notes in Chinese](docs/config.md)
