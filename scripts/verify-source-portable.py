#!/usr/bin/env python3
"""Cross-platform architecture and safety contract for QuickSift source."""
from __future__ import annotations

import argparse
import importlib.util
import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path

OBSOLETE_SUFFIXES = (".inl",)
REQUIRED_MODULES = (
    "src/app/application_support.cpp",
    "src/app/application_text_io.cpp",
    "src/app/quicksift_application.cpp",
    "src/core/catalog_store.cpp",
    "src/core/catalog_store_mutation.cpp",
    "src/core/path_identity.cpp",
    "src/core/performance_policy.cpp",
    "src/core/face_policy.cpp",
    "src/core/face_quality_policy.cpp",
    "src/core/face_detection_policy.cpp",
    "src/core/selection_store.cpp",
    "src/core/history_store.cpp",
    "src/core/history_store_memory.cpp",
    "src/review/thumbnail_layout.cpp",
    "src/review/thumbnail_prefetch_policy.cpp",
    "src/review/review_state_model.cpp",
    "src/review/review_async_policy.cpp",
    "src/review/view_transform_policy.cpp",
    "src/core/metadata_state.cpp",
    "src/platform/storage_space.cpp",
    "src/work/background_work_engine.cpp",
    "src/work/background_decode_policy.cpp",
    "src/work/background_performance_controller.cpp",
    "src/work/folder_scanner.cpp",
    "src/ui/ui_design_system.cpp",
    "src/ui/framework/ui_models.cpp",
    "src/ui/framework/macos_ui_framework.cpp",
    "src/ui/framework/macos_ui_framework_gdi.cpp",
    "src/ui/framework/macos_ui_framework_popup.cpp",
    "src/ui/framework/macos_ui_framework_d2d.cpp",
    "src/ui/document_and_menu_models.cpp",
    "src/ui/app_theme_documents_and_localization.cpp",
    "src/ui/main_window_chrome_and_messages.cpp",
    "src/ui/main_window_controls_layout_and_painting.cpp",
    "src/ui/popup_menus_commands_and_folder_tree.cpp",
    "src/ui/catalog_loading_and_result_integration.cpp",
    "src/ui/graphics_resources_and_image_cache.cpp",
    "src/ui/canvas_rendering_and_overlays.cpp",
    "src/ui/view_state_controller.cpp",
    "src/ui/face_analysis_controller.cpp",
    "src/ui/viewport_prefetch_controller.cpp",
    "src/ui/performance_policy_controller.cpp",
    "src/ui/navigation_input_and_session.cpp",
    "src/ui/metadata_history_and_file_safety.cpp",
    "src/ui/settings_filters_and_file_commands.cpp",
    "src/transactions/file_transaction.cpp",
    "src/transactions/file_history_replay.cpp",
    "src/transactions/file_history_group_replay.cpp",
    "src/transactions/file_transaction_service.cpp",
    "src/transactions/metadata_transaction_service.cpp",
    "src/transactions/transaction_coordinator.cpp",
    "src/transactions/verified_file_operations_windows.cpp",
    "src/transactions/verified_file_move_windows.cpp",
    # 0.9.4.0 polish: priority model, write lane, error catalog, localized write lane UI.
    "src/core/priority_policy.cpp",
    "src/core/write_retry_policy.cpp",
    "src/core/metadata_edit_queue.cpp",
    "src/core/user_error_catalog.cpp",
    "src/ui/metadata_write_lane_controller.cpp",
)


def fail(message: str) -> None:
    raise RuntimeError(message)


def read(root: Path, relative: str) -> str:
    path = root / relative
    if not path.is_file():
        fail(f"missing required file: {relative}")
    return path.read_text(encoding="utf-8")


def release_metadata(root: Path) -> dict[str, str]:
    header = read(root, "src/version.h")
    product = re.search(r'#define\s+QS_VERSION_STRING\s+"([^"]+)"', header)
    file_version = re.search(r'#define\s+QS_VERSION_FILE_STRING\s+"([^"]+)"', header)
    package = re.search(r'#define\s+QS_VERSION_PACKAGE_STRING\s+"([^"]+)"', header)
    if not product or not file_version or not package:
        fail("src/version.h is missing one or more canonical QuickSift version macros")
    product_version = product.group(1)
    file_version_value = file_version.group(1)
    package_version = package.group(1)
    if not re.fullmatch(r"\d+\.\d+\.\d+\.0", file_version_value):
        fail(f"Windows/MSIX file version must have a zero revision component; got {file_version_value}")
    return {
        "product": product_version,
        "file": file_version_value,
        "package": package_version,
        "slug": re.sub(r"\s+", "-", product_version),
        "msix": file_version_value,
    }


def strip_cpp(text: str) -> str:
    """Replace comments and string/character contents while preserving newlines."""
    output: list[str] = []
    index = 0
    length = len(text)
    state = "code"
    raw_end = ""
    while index < length:
        char = text[index]
        next_char = text[index + 1] if index + 1 < length else ""
        if state == "code":
            if char == "/" and next_char == "/":
                output.extend("  "); index += 2; state = "line_comment"; continue
            if char == "/" and next_char == "*":
                output.extend("  "); index += 2; state = "block_comment"; continue
            raw_match = re.match(r'(?:u8|u|U|L)?R"([^ ()\\\t\r\n]{0,16})\(', text[index:])
            if raw_match:
                token = raw_match.group(0)
                raw_end = ")" + raw_match.group(1) + '"'
                output.extend(" " * len(token)); index += len(token); state = "raw_string"; continue
            if char == '"':
                output.append(" "); index += 1; state = "string"; continue
            if char == "'":
                numeric_prefix = re.search(r"(?:0[xX][0-9A-Fa-f]+|[0-9][0-9A-Za-z]*)$",
                    text[max(0, index - 32):index])
                if numeric_prefix and next_char.isalnum():
                    output.append(char); index += 1; continue
                output.append(" "); index += 1; state = "character"; continue
            output.append(char); index += 1; continue
        if state == "line_comment":
            if char == "\n": output.append("\n"); state = "code"
            else: output.append(" ")
            index += 1; continue
        if state == "block_comment":
            if char == "*" and next_char == "/":
                output.extend("  "); index += 2; state = "code"
            else:
                output.append("\n" if char == "\n" else " "); index += 1
            continue
        if state == "raw_string":
            if text.startswith(raw_end, index):
                output.extend(" " * len(raw_end)); index += len(raw_end); state = "code"
            else:
                output.append("\n" if char == "\n" else " "); index += 1
            continue
        if state in {"string", "character"}:
            if char == "\\" and index + 1 < length:
                output.append(" "); output.append("\n" if next_char == "\n" else " "); index += 2; continue
            terminator = '"' if state == "string" else "'"
            if char == terminator:
                output.append(" "); index += 1; state = "code"
            else:
                output.append("\n" if char == "\n" else " "); index += 1
            continue
    if state in {"block_comment", "string", "character", "raw_string"}:
        fail(f"unterminated C++ lexical construct: {state}")
    return "".join(output)


def check_balanced(path: Path) -> None:
    clean = strip_cpp(path.read_text(encoding="utf-8"))
    stack: list[tuple[str, int]] = []
    pairs = {')': '(', ']': '[', '}': '{'}
    line = 1
    for char in clean:
        if char == "\n": line += 1
        elif char in "([{": stack.append((char, line))
        elif char in ")]}":
            if not stack or stack[-1][0] != pairs[char]:
                fail(f"{path}: unmatched {char} near line {line}")
            stack.pop()
    if stack:
        char, opening = stack[-1]
        fail(f"{path}: unmatched {char} opened near line {opening}")


def app_internal_text(root: Path) -> str:
    """The QuickSiftApplicationImpl declaration: the internal header plus the plain
    state structs it inherits (src/app/state/*.h, 0.9.5.0 round 19)."""
    text = read(root, "src/app/quicksift_application_internal.h")
    for path in sorted((root / "src" / "app" / "state").glob("*.h")):
        text += "\n" + path.read_text(encoding="utf-8-sig")
    return text


def function_body(text: str, signature: str) -> str:
    start = text.find(signature)
    if start < 0: fail(f"missing function: {signature}")
    opening = text.find("{", start)
    if opening < 0: fail(f"missing function body: {signature}")
    clean = strip_cpp(text[opening:])
    depth = 0
    for index, char in enumerate(clean):
        if char == "{": depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0: return text[opening:opening + index + 1]
    fail(f"unterminated function body: {signature}")
    return ""


def verify(root: Path) -> None:
    versions = release_metadata(root)
    for required in ("CMakeLists.txt", "CODE_GUIDE.md", "ARCHITECTURE.md", "TESTING.md",
                     "build.cmd", "build-release.cmd", "build.bat", "package-msix.bat",
                     "open-in-visual-studio.cmd", "LICENSE", "SOURCE_CODE.txt",
                     "scripts/verify-source.ps1", "scripts/build.ps1", "scripts/package-msix.ps1",
                     "scripts/build-failure-help.ps1", "scripts/check-build-failure-help.ps1",
                     "packaging/msix/AppxManifest.xml.in",
                     "packaging/msix/Assets/StoreLogo.png",
                     "packaging/msix/Assets/Square44x44Logo.png",
                     "packaging/msix/Assets/Square150x150Logo.png",
                     "src/platform/application_data_paths.h"):
        read(root, required) if not required.endswith(".png") else (root / required).is_file() or fail(f"missing required file: {required}")

    powershell_verifier = read(root, "scripts/verify-source.ps1")
    for token in ("metadata_transaction_execution.cpp", "$MetadataTransactionText",
                  "$MetadataExecutionText"):
        if token not in powershell_verifier:
            fail(f"Windows source verifier is stale relative to split metadata execution: {token}")
    for token in ("function Assert-PerformanceContract",
                  "Assert-PerformanceContract 'IsThumbnailPathCurrent'"):
        if token not in powershell_verifier:
            fail(f"Windows adaptive-performance verifier lacks the robust contract assertion: {token}")
    if "foreach ($Contract in @(" in powershell_verifier:
        fail("Windows adaptive-performance verifier reintroduced the fragile nested-array contract loop")

    build_script = read(root, "scripts/build.ps1")
    for token in (
        "Stream native output live",
        "Start-Transcript -Path $BuildLogPath -Force",
        "QuickSift-BuildLog-{0}.txt",
        "'--fresh'",
        "Only retry when the diagnostics point to a stale/incomplete",
        "Remove-Item -LiteralPath $InstalledDir -Recurse -Force",
        "Full build transcript: $BuildLogPath",
    ):
        if token not in build_script:
            fail(f"Windows build wrapper lacks resilient configure/diagnostic behavior: {token}")
    if "$CapturedOutput = @(& $FilePath @Arguments 2>&1)" in build_script:
        fail("Windows build wrapper buffers native output instead of streaming it")
    if "[Collections.Generic.Queue[string]]::new()" in build_script or "while ($Tail.Count -gt 30)" in build_script:
        fail("Windows build wrapper still truncates retained build output")
    if "-DQS_BUILD_TESTS=OFF" in build_script or "[switch]$SkipTests" in build_script:
        fail("Retired CTest build controls remain in the Windows build wrapper")

    cmake = read(root, "CMakeLists.txt")
    if "include(CTest)" in cmake or "QS_BUILD_TESTS" in cmake or "enable_testing()" in cmake:
        fail("Retired CTest configuration remains in CMakeLists.txt")
    presets = read(root, "CMakePresets.json")
    if '"testPresets"' in presets or "QS_BUILD_TESTS" in presets:
        fail("Retired CTest configuration remains in CMakePresets.json")

    # Guard native-only compile integration that the Linux portable target cannot compile.
    runtime_support_header = read(root, "src/runtime_support.h")
    if "#include <unordered_map>" not in runtime_support_header:
        fail("native runtime support uses std::unordered_map without its direct include")
    application_support_header = read(root, "src/app/application_support.h")
    application_support = read(root, "src/app/application_support.cpp")
    if "extern std::atomic<unsigned> gRetainedWicDecoderSessions" not in application_support_header or \
            "std::atomic<unsigned> gRetainedWicDecoderSessions" not in application_support:
        fail("retained WIC decoder-session policy is not shared across worker translation units")
    metadata_ui = read(root, "src/ui/metadata_history_and_file_safety.cpp")
    if ("ID_PICK_STATE_MENU" not in metadata_ui or
            re.search(r"(?<![A-Z0-9_])ID_UNMARK(?![A-Z0-9_])", metadata_ui) or
            re.search(r"(?<![A-Z0-9_])ID_PICK(?![A-Z0-9_])", metadata_ui) or
            re.search(r"(?<![A-Z0-9_])ID_REJECT(?![A-Z0-9_])", metadata_ui)):
        fail("metadata UI repaint contract still references removed standalone Pick/Reject/Unmark controls")
    viewport_controller_native = read(root, "src/ui/viewport_prefetch_controller.cpp")
    if "const uint64_t viewportEpoch = PublishThumbnailViewport(0, {});" in viewport_controller_native:
        fail("predictive prefetch retains an unused viewport epoch under MSVC warnings-as-errors")

    # 0.9.5.0 round 11: early theme, central relocalize pass, shared checkboxes.
    run_body = function_body(read(root, "src/app/quicksift_application.cpp"), "int QuickSiftApplicationImpl::Run(")
    early = run_body.find("LoadEarlyPresentationSettings()")
    if early < 0 or not (early < run_body.find("RegisterClasses()") < run_body.find("CreateMainWindow(")):
        fail("theme/language must be loaded (LoadEarlyPresentationSettings) before any window class or window is created")
    ui_sources = {path: path.read_text(encoding="utf-8", errors="replace") for path in (root / "src").rglob("*.cpp")}
    all_ui = "\n".join(ui_sources.values())
    if "controlTextKeys_[id]" not in function_body(read(root, "src/ui/main_window_controls_layout_and_painting.cpp"),
            "bool QuickSiftApplicationImpl::CreateMainWindowButton("):
        fail("CreateMainWindowButton must register every caption for the relocalize pass")
    relocalize = function_body(read(root, "src/ui/app_theme_documents_and_localization.cpp"),
        "void QuickSiftApplicationImpl::RefreshLocalizedText(")
    for token in ("controlTextKeys_", "LayoutControls(", "RefreshOpenDocumentWindows()", "UpdateBlockingWaitDialog()",
            "userCommentLabel_", "settingsSectionLabels_", "InvalidateCanvas()"):
        if token not in relocalize:
            fail(f"central relocalize pass does not cover {token}")
    for name in sorted(set(re.findall(r"void QuickSiftApplicationImpl::(Update\w+Button)\(\)", all_ui))):
        if name + "()" not in relocalize:
            fail(f"central relocalize pass does not refresh {name}")
    for path, text in ui_sources.items():
        if re.search(r"\bBS_(AUTO)?CHECKBOX\b", strip_cpp(text)):
            fail(f"{path}: native Win32 checkbox; use the shared custom-drawn PaintCheckbox style")
    apply_theme = function_body(read(root, "src/ui/app_theme_documents_and_localization.cpp"),
        "void QuickSiftApplicationImpl::ApplyTheme(")
    for token in ("flyoutBackdrop_", "RDW_ALLCHILDREN"):
        if token not in apply_theme:
            fail(f"ApplyTheme does not redraw {token}")

    main = read(root, "src/main.cpp")
    if "class QuickSiftApplication" in main or '#include "ui/' in main:
        fail("src/main.cpp is not a thin process entry point")
    if "wWinMain" not in main or '#include "app/quicksift_application.h"' not in main:
        fail("src/main.cpp does not route through the application composition root")

    app_header = read(root, "src/app/quicksift_application.h")
    app_internal_header = read(root, "src/app/quicksift_application_internal.h")
    if app_header.count("class QuickSiftApplication {") != 1 or \
            "class QuickSiftApplicationImpl;" not in app_header or \
            "std::unique_ptr<QuickSiftApplicationImpl>" not in app_header:
        fail("QuickSiftApplication does not use the stable PIMPL boundary")
    if not app_internal_header.startswith("// OWNER:") or \
            len(re.findall(r"class QuickSiftApplicationImpl\s*(?::[^{]*)?\{", app_internal_header)) != 1:
        fail("the private application implementation boundary is missing")
    if "src/app/quicksift_application_internal.h" not in read(root, "CMakeLists.txt"):
        fail("the private application implementation header is not registered in CMake")

    obsolete = [p.relative_to(root).as_posix() for p in (root / "src").rglob("*")
                if p.is_file() and p.suffix in OBSOLETE_SUFFIXES]
    if obsolete:
        fail("obsolete inline implementation fragments remain: " + ", ".join(sorted(obsolete)))

    generated = [path.relative_to(root).as_posix() for path in root.rglob("*")
                 if path.is_dir() and
                 (path.name in {".vs", "CMakeFiles", "bin", "dist"} or
                  path.name == "build" or path.name.startswith("build-"))]
    if generated:
        fail("generated build directories remain in the source tree: " +
             ", ".join(sorted(generated)))
    forbidden = [path.relative_to(root).as_posix() for path in root.rglob("*")
                 if path.is_file() and
                 (re.search(r"\.(?:orig|rej|user|suo)$", path.name) or
                  ".before-" in path.name or path.name.endswith("~"))]
    if forbidden:
        fail("backup/editor files remain in the source tree: " +
             ", ".join(sorted(forbidden)))

    cmake = read(root, "CMakeLists.txt")
    for module in REQUIRED_MODULES:
        if module not in cmake:
            fail(f"compiled module is not registered in CMake: {module}")
    unregistered = [path.relative_to(root).as_posix()
                    for path in (root / "src").rglob("*.cpp")
                    if path.relative_to(root).as_posix() not in cmake]
    if unregistered:
        fail("compiled source is not registered in CMake: " +
             ", ".join(sorted(unregistered)))

    for path in (root / "src").rglob("*"):
        if path.is_file() and path.suffix in {".cpp", ".h"}:
            check_balanced(path)

    for token in (
        "VS_STARTUP_PROJECT QuickSift",
        "CMAKE_MSVC_RUNTIME_LIBRARY", "QS_WARNINGS_AS_ERRORS",
        "configure_file(", "resource.rc.in", "QS_VERSION_RESOURCE",
        "QS_VERSION_RESOURCE_RES", "QS_VERSION_RESOURCE_OBJECT", "add_custom_command(",
        "CMAKE_RC_COMPILER", "QS_CVTRES_COMPILER", "QuickSiftVersion.res",
        "QuickSiftVersion.obj", "EXTERNAL_OBJECT TRUE", "list(APPEND QS_APP_SOURCES",
        "/DEPENDENTLOADFLAG:0x800",
    ):
        if token not in cmake: fail(f"CMake is missing required target/contract: {token}")

    version_resource = read(root, "resource.rc.in")
    for token in (
        "1 VERSIONINFO",
        "FILEVERSION @PROJECT_VERSION_MAJOR@,@PROJECT_VERSION_MINOR@,@PROJECT_VERSION_PATCH@,@PROJECT_VERSION_TWEAK@",
        'VALUE "CompanyName", "Vo Hoang Tri Dung\\0"',
        'VALUE "FileDescription", "QuickSift — Fast Photo Culling for Windows\\0"',
        'VALUE "FileVersion", "@QS_FILE_VERSION@\\0"',
        'VALUE "LegalCopyright", "Copyright © 2026 Vo Hoang Tri Dung\\0"',
        'VALUE "ProductVersion", "@QS_DISPLAY_VERSION@\\0"',
        'VALUE "Comments", "https://quicksift.pages.dev/\\0"',
        'IDI_QS ICON "@QS_ICON_RESOURCE_PATH@"',
    ):

        if token not in version_resource:
            fail(f"version-resource template is missing: {token}")
    if "VS_VERSION_INFO VERSIONINFO" in version_resource:
        fail("version-resource template must use numeric resource ID 1, not an undefined VS_VERSION_INFO identifier")

    binary_verifier = read(root, "scripts/verify-binary.ps1")
    for token in ("Get-PeDependentLoadFlags",
                  "IMAGE_LOAD_CONFIG_DIRECTORY",
                  "DependentLoadFlagsOffset = 78",
                  "$PeLoadConfiguration.Flags -band 0x800"):
        if token not in binary_verifier:
            fail(f"binary verifier is missing direct PE dependent-load verification: {token}")
    if '$ExpectedProductVersion' not in binary_verifier:
        fail("binary verifier must report the defined $ExpectedProductVersion variable")
    if re.search(r'\$ExpectedVersion(?![A-Za-z0-9_])', binary_verifier):
        fail("binary verifier references undefined $ExpectedVersion under PowerShell StrictMode")

    worker_execution = read(root, "src/work/background_work_engine.cpp")
    worker_policy = read(root, "src/work/background_performance_controller.cpp")
    worker_header = read(root, "src/work/background_work_engine.h")
    if ("WorkerTelemetrySnapshot Telemetry() const" in worker_header and
            "mutable std::mutex mutex_;" not in worker_header):
        fail("Worker::Telemetry() const would instantiate lock_guard<const mutex> under MSVC")
    worker = worker_execution + worker_policy
    if "BackgroundCompletionQueue" not in worker or "WM_APP_BACKGROUND_COMPLETION" not in worker:
        fail("background work does not use the owned completion channel")
    if re.search(r"PostMessageW?\s*\([^;]*reinterpret_cast<LPARAM>", worker, re.S):
        fail("background work posts raw pointer payloads through Win32 messages")
    if "BeginExclusivePathWrites" not in worker_policy or "BlockPathsAndWait" not in worker_policy:
        fail("metadata batches no longer use path-scoped decoder/read-ahead handoff")
    if "PushWait" not in worker_execution:
        fail("critical worker completions can be dropped when the completion queue is full")

    performance_policy = read(root, "src/core/performance_policy.cpp")
    completion_queue = read(root, "src/work/background_completion_queue.h")
    adaptive_controller = read(root, "src/ui/performance_policy_controller.cpp")
    viewport_controller = read(root, "src/ui/viewport_prefetch_controller.cpp")
    decode_budget = read(root, "src/core/decode_budget.cpp")
    for token, source in (
        ("Stable governor", adaptive_controller + performance_policy),
        ("activeDecodePermits", performance_policy),
        ("codecThreadsPerDecode", performance_policy + worker_policy),
        ("reusableBufferLimit", performance_policy + worker_policy),
        ("allowOversizedDecode", performance_policy),
        ("OversizedActive", decode_budget + worker_execution + worker_policy),
        ("HighestPriorityWaiterLocked", decode_budget),
        ("TryPopNext", completion_queue),
        ("OldestAgeMilliseconds", completion_queue),
        ("uiCompletionTimeBudget", adaptive_controller + read(root, "src/ui/catalog_loading_and_result_integration.cpp")),
        ("PublishThumbnailViewport", viewport_controller),
        ("ApplyThumbnailViewport", viewport_controller + worker_policy),
        ("IsThumbnailPathCurrent", viewport_controller + worker_policy + worker_execution),
        ("precedingBatch", completion_queue),
        ("ShouldServiceIdleAfterForegroundBurst", worker_execution),
    ):
        if token not in source:
            fail(f"adaptive performance contract is missing: {token}")

    scanner = read(root, "src/work/folder_scanner.cpp")
    if "BackgroundCompletionQueue" not in scanner or "WM_APP_BACKGROUND_COMPLETION" not in scanner:
        fail("folder scanning does not use the owned completion channel")
    if "PushWait" not in scanner or "PushTerminal" not in scanner:
        fail("folder scanner lacks bounded batch and stop-independent terminal delivery")
    for token in ("ScanCompletionStatus::Failed", "ScanCompletionStatus::Partial",
                  "GetLastError()", "ERROR_NO_MORE_FILES"):
        if token not in scanner:
            fail(f"folder scanner error reporting is missing {token}")
    if re.search(r"PostMessageW?\s*\([^;]*reinterpret_cast<LPARAM>", scanner, re.S):
        fail("folder scanning posts raw pointer payloads through Win32 messages")
    for forbidden in ("SourceStampFor(candidate)", "MetadataStampFor(candidate)",
                      "last_write_time(candidate)"):
        if forbidden in scanner:
            fail(f"folder discovery performs expensive per-file hydration: {forbidden}")
    cancel_body = function_body(scanner, "void FolderScanner::Cancel")
    if "join()" in cancel_body:
        fail("folder-scan cancellation can synchronously join on the UI thread")

    thumbnail_requests = read(root, "src/ui/graphics_resources_and_image_cache.cpp")
    if "thumbnailViewportEpoch" not in thumbnail_requests and "reviewState_.Epochs().thumbnailViewport" not in thumbnail_requests:
        fail("renderer-triggered thumbnail fallback can bypass the model-owned viewport epoch")

    thumbnail_layout = read(root, "src/review/thumbnail_layout.cpp")
    for token in ("cellHeight", "HitTestThumbnail", "ScrollToRevealThumbnail",
                  "ScrollToCenterThumbnail"):
        if token not in thumbnail_layout:
            fail(f"shared thumbnail-layout contract is missing: {token}")

    thumbnail_prefetch = read(root, "src/review/thumbnail_prefetch_policy.cpp") + read(
        root, "src/review/thumbnail_prefetch_policy.h")
    for token in ("ComputeScrollLoadBudget", "ScrollMotionPhase", "ConcurrentThumbnailDecodeCap",
                  "EffectiveVelocityPixelsPerSecond", "placeholdersOnly"):
        if token not in thumbnail_prefetch:
            fail(f"thumbnail scroll-load policy contract is missing: {token}")
    viewport_prefetch = read(root, "src/ui/viewport_prefetch_controller.cpp")
    for token in ("CurrentThumbnailScrollLoadBudget", "ApplyThumbnailScrollLoadBudget",
                  "ThumbnailScrollPrefersPlaceholders", "ClearThumbnailScrollMotionAdmission"):
        if token not in viewport_prefetch:
            fail(f"viewport scroll-load wiring is missing: {token}")

    data_paths = read(root, "src/platform/application_data_paths.h")
    diagnostics = read(root, "src/diagnostics/diagnostic_log.cpp")
    persistent_cache = read(root, "src/persistent_cache.cpp")
    session_controller = read(root, "src/ui/navigation_input_and_session.cpp")
    main_entry = read(root, "src/main.cpp")
    for token in ("GetCurrentPackageFullName", "GetCurrentPackageFamilyName",
                  'L"Packages"', 'L"LocalState"', 'L"QuickSiftData"',
                  'root / L".cache"', 'root / L"QuickSift.session.ini"',
                  "Never fall back to the executable directory for a packaged process"):
        if token not in data_paths:
            fail(f"portable/MSIX data-root contract is missing: {token}")
    for token in ("CleanupOldDiagnosticFiles", "core/log_retention.h", "ProbeDirectoryWriteAccess",
                  "platform::DataRootPath()", "platform::CacheDirectoryPath()"):
        if token not in diagnostics:
            fail(f"diagnostic retention/data-root contract is missing: {token}")
    if ("platform::CacheDirectoryPath()" not in persistent_cache or
            ": baseDirectory_(quicksift::platform::CacheDirectoryPath())" not in persistent_cache):
        fail("persistent cache is not exclusively rooted below the canonical runtime data root")
    for forbidden in ("TryMigrateLegacyDirectory", "PreviousQuickSiftUserCacheDirectory"):
        if forbidden in persistent_cache:
            fail(f"obsolete cache/database compatibility remains: {forbidden}")
    # Schema v2 (0.9.4.0): the only permitted in-place upgrade is the explicit,
    # versioned v1 -> v2 step in MigrateSchema; every other mismatch rebuilds.
    migrate_start = persistent_cache.find("bool PersistentCache::MigrateSchema(int fromVersion)")
    migrate_end = persistent_cache.find("bool PersistentCache::InitializeSchema()", max(migrate_start, 0))
    if migrate_start < 0 or migrate_end < 0:
        fail("versioned cache schema migration (MigrateSchema before InitializeSchema) is missing")
    outside_migration = persistent_cache[:migrate_start] + persistent_cache[migrate_end:]
    if "ALTER TABLE image_records" in outside_migration:
        fail("unversioned cache/database compatibility remains: ALTER TABLE image_records outside MigrateSchema")
    for token in ("kDatabaseSchemaVersion = 3", 'PRAGMA user_version;',
                  '"PRAGMA user_version=" + std::to_string(kDatabaseSchemaVersion)',
                  "error != SQLITE_SCHEMA", "fromVersion < 1", "MigrateSchema(storedVersion)",
                  "face_quality_version", "face_selection", "core::kFaceQualityAnalysisVersion",
                  "camera_settings_known", "LookupCameraSettings", "UpdateCameraSettings"):
        if token not in persistent_cache:
            fail(f"versioned database schema contract is missing: {token}")
    if "platform::SessionFilePath()" not in session_controller:
        fail("session persistence is not rooted below the canonical runtime data root")
    if ("if (!quicksift::diagnostics::Initialize())" not in main_entry or
            "RunningWithPackageIdentity" not in main_entry or "MessageBoxW" not in main_entry):
        fail("startup does not enforce writable portable/MSIX runtime data")

    msix_script = read(root, "scripts/package-msix.ps1")
    msix_manifest = read(root, "packaging/msix/AppxManifest.xml.in")
    for token in ("QS_MSIX_IDENTITY_NAME", "QS_MSIX_PUBLISHER", "QS_SOURCE_URL",
                  "makeappx.exe", "QS_VERSION_FILE_STRING", "QS_VERSION_STRING"):
        if token not in msix_script:
            fail(f"MSIX packaging contract is missing: {token}")
    manifest_version = re.search(r'<Identity\b[^>]*\bVersion="([^"]+)"', msix_manifest)
    if not manifest_version:
        fail("MSIX manifest does not declare an Identity Version")
    if manifest_version.group(1) != versions["msix"]:
        fail(f"MSIX manifest version {manifest_version.group(1)!r} does not match canonical file version {versions['msix']!r} from src/version.h")
    for token in ('EntryPoint="Windows.FullTrustApplication"', 'Name="Windows.Desktop"',
                  'PublisherDisplayName>Vo Hoang Tri Dung<', 'runFullTrust', 'QuickSift.exe'):
        if token not in msix_manifest:
            fail(f"MSIX manifest contract is missing: {token}")

    textual_suffixes = {".cpp", ".h", ".md", ".txt", ".ps1", ".py", ".json", ".in", ".cmd", ".bat", ".xml"}
    previous_product_tokens = ("quick" + "photo", "photo" + "shortlisting")
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in textual_suffixes:
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            if any(token in text for token in previous_product_tokens):
                fail(f"previous product identity remains in release source: {path.relative_to(root)}")

    path_owner = root / "src/platform/application_data_paths.h"
    for path in (root / "src").rglob("*"):
        if path.is_file() and path.suffix in {".cpp", ".h"} and path != path_owner:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "ExecutableDirectory(" in text or "current_path(" in text:
                fail(f"executable/current-directory ownership escaped the package path resolver: {path.relative_to(root)}")
    source_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in (root / "src").rglob("*")
        if path.is_file() and path.suffix in {".cpp", ".h"}
    )
    # One audited self-launch: isolated Shell preview, never an arbitrary executable.
    shell_service = read(root, "src/work/shell_preview_service.cpp")
    if shell_service.count("CreateProcessW(") != 1:
        fail("Shell preview must have exactly one audited self-launch")
    for token in ("GetModuleFileNameW(nullptr", "CreateProcessW(executable, command.data()",
                  "PROC_THREAD_ATTRIBUTE_HANDLE_LIST", "CREATE_SUSPENDED", "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
                  "AssignProcessToJobObject", "WaitForSingleObject(child.value, 50)", "kShellPreviewTimeoutMs"):
        if token not in shell_service:
            fail("Shell preview isolation contract missing: " + token)
    source_text = source_text.replace(shell_service, shell_service.replace("CreateProcessW(", "AuditedSelfLaunch("))
    for forbidden in ("WriteProcessMemory(", "CreateRemoteThread(", "PAGE_EXECUTE_READWRITE",
                      "VirtualProtect(", "ShellExecuteW(", "CreateProcessW(", "WinExec(",
                      "URLDownloadToFile"):
        if forbidden in source_text:
            fail(f"packaged-release hygiene forbids unexpected self-modifying/process-launch primitive: {forbidden}")

    settings = read(root, "src/ui/settings_filters_and_file_commands.cpp")
    for signature in ("void QuickSiftApplicationImpl::ShowFormatsMenu",
                      "void QuickSiftApplicationImpl::ShowDateFilterMenu"):
        if "LoadFolder(currentFolder_)" in function_body(settings, signature):
            fail(f"presentation filter still forces a full folder rescan: {signature}")
    operation = function_body(settings, "void QuickSiftApplicationImpl::FileOperation")
    if "transactions_.SubmitFile" not in operation:
        fail("FileOperation does not submit an immutable asynchronous transaction")
    if re.search(r"\b(?:CopyPath|MovePath|RemoveIfFingerprintMatches)\s*\(", operation):
        fail("FileOperation executes verified transfer primitives on the UI thread")

    # Release contract: RAW preview-only mode must be literal, persisted, and race-safe.
    bundled_codecs = read(root, "src/bundled_codecs.cpp")
    bundled_header = read(root, "src/bundled_codecs.h")
    worker_header = read(root, "src/work/background_work_engine.h")
    worker_source = read(root, "src/work/background_work_engine.cpp") + read(
        root, "src/work/background_decode_policy.cpp")
    graphics_cache = read(root, "src/ui/graphics_resources_and_image_cache.cpp")
    canvas_rendering = read(root, "src/ui/canvas_rendering_and_overlays.cpp")
    result_integration = read(root, "src/ui/catalog_loading_and_result_integration.cpp")
    app_internal_release = app_internal_text(root)
    for token in ("Load only JPG previews for RAW", "ID_SETTING_RAW_JPEG_PREVIEWS_ONLY",
                  "SetRawJpegPreviewOnly", "LoadOnlyRawJpegPreviews"):
        # The caption lives in the pane control catalog (the old Settings popup menu was dead code).
        if token not in settings + session_controller + worker_header + read(root, "src/ui/ui_control_catalog.h"):
            fail(f"RAW JPG-preview-only setting contract is missing: {token}")
    for token in ("rawJpegPreviewOnly", "thumbnail->type != LIBRAW_IMAGE_JPEG",
                  "options.rawJpegPreviewOnly || Cancelled(options)"):
        if token not in bundled_header + bundled_codecs:
            fail(f"RAW JPG-preview-only codec guard is missing: {token}")
    for token in ("rawJpegPreviewOnly_", "raw-jpeg-only", "aRawJpegOnly == bRawJpegOnly",
                  "job.rawJpegPreviewOnly != RawPreviewOnlyFor(job.path)",
                  "desiredVisualTargets_.clear()"):
        if token not in worker_header + worker_source:
            fail(f"RAW decode-policy queue/coalescing guard is missing: {token}")
    if "!rawJpegOnly" not in worker_source and "sourceJob.rawJpegPreviewOnly" not in worker_source:
        fail("RAW JPG-preview-only mode can consume or persist ambiguous bitmap/tile cache pixels")
    if "if (IsRawExtension(photo.extension) && RawPreviewOnlyFor(photo.path.native())) return;" not in canvas_rendering:
        fail("RAW JPG-preview-only mode can still request deep-zoom RAW tiles")
    if "result->kind == JobKind::DecodeTile || !result->previewOnly" not in result_integration:
        fail("late full-RAW pixels are not rejected after the JPG-preview-only toggle changes")
    if "if (rawJpegOnly) requestFull = false;" not in graphics_cache:
        fail("RAW JPG-preview-only display requests can still promote to full RAW decode")
    if "bool loadOnlyRawJpegPreviews_ = true;" not in app_internal_release:
        fail("RAW JPG-preview-only setting must default to on (0.9.6.0)")
    # 0.9.6.0: zoom past Fit decodes the one zoomed RAW in full; worker and UI agree.
    decode_policy = read(root, "src/work/background_decode_policy.cpp")
    if "fullRawOverrideHash_" not in decode_policy or "SetFullRawOverridePath" not in graphics_cache or \
            "UpdateFullRawOverride(reviewState_.SinglePath()" not in canvas_rendering:
        fail("JPG-preview mode no longer decodes the full RAW when Single View zooms past Fit")
    migration = read(root, "src/core/settings_migration.h")
    session_io = read(root, "src/ui/navigation_input_and_session.cpp")
    if "kCurrentSettingsVersion" not in migration or "SettingsVersion" not in session_io or \
            "RawPreviewSetting(" not in session_io:
        fail("settings migration (SettingsVersion / RawPreviewSetting) is not wired into the session store")
    # 0.9.6.0: Lightroom/Capture One reject interop goes through one policy in every writer.
    for rel in ("src/embedded_metadata.cpp", "src/app/application_support.cpp"):
        if "EncodeRatingAndPick(" not in read(root, rel):
            fail(f"{rel} writes rating/pick without xmp_interop::EncodeRatingAndPick")
    for rel in ("src/embedded_metadata.cpp", "src/app/application_support.cpp", "src/metadata/jpeg_xmp_locator.cpp"):
        if "DecodeRatingAndPick(" not in read(root, rel):
            fail(f"{rel} reads rating/pick without xmp_interop::DecodeRatingAndPick")
    # 0.9.6.0: one shortcut table drives OnKeyDown and the ? cheat sheet.
    on_key_down = function_body(session_io, "void QuickSiftApplicationImpl::OnKeyDown(")
    if "DispatchShortcut(" not in on_key_down or re.search(r"key\s*==\s*'[A-Z0-9]'", on_key_down):
        fail("OnKeyDown must dispatch through core/keyboard_shortcuts.h, not compare key literals")
    sheet = read(root, "src/ui/shortcut_sheet_and_tips_overlay.cpp")
    if "kShortcuts" not in sheet or "Create" in function_body(sheet, "void QuickSiftApplicationImpl::DrawShortcutSheetOverlay("):
        fail("the shortcut sheet must be generated from kShortcuts and must not create resources per frame")

    transactions = "".join((
        read(root, "src/transactions/file_transaction.cpp"),
        read(root, "src/transactions/file_transaction_group_support.h"),
        read(root, "src/transactions/file_history_replay.cpp"),
        read(root, "src/transactions/file_history_group_replay.cpp"),
    ))
    for token in ("cancellationRequested", "RemoveIfUnchanged", "MoveIfUnchanged",
                  "CopyIfUnchanged", "replayCompleted", "historyItems",
                  "lastingTransferItems", "completed media groups remain recorded",
                  "owners", "companion", "groupId", "CompensateUndo", "CompensateRedo"):
        if token not in transactions: fail(f"transaction executor is missing {token}")

    file_tx_header = read(root, "src/transactions/file_transaction.h")
    file_tx_service = read(root, "src/transactions/file_transaction_service.cpp")
    file_tx_service_header = read(root, "src/transactions/file_transaction_service.h")
    coordinator_header_release = read(root, "src/transactions/transaction_coordinator.h")
    popup_status = read(root, "src/ui/popup_menus_commands_and_folder_tree.cpp")
    navigation_timers = read(root, "src/ui/navigation_input_and_session.cpp")
    app_support_header = read(root, "src/app/application_support.h")
    for token in ("FileTransactionProgress", "completedFiles", "totalFiles",
                  "FileTransactionProgressSink"):
        if token not in file_tx_header:
            fail(f"file-operation progress model is missing: {token}")
    for token in ("completedFiles += group.owners.size()",
                  "progressSink(completedFiles, totalFiles)"):
        if token not in transactions:
            fail(f"file-operation progress does not count committed media files correctly: {token}")
    if "progressSink(completedFiles, totalFiles)" in transactions and             transactions.index("progressSink(completedFiles, totalFiles)") < transactions.index("if (groupSucceeded)"):
        fail("file-operation progress can advance before a media group commits")
    for token in ("Progress() const", "progressStartedAt_", "progress_->token != token"):
        if token not in file_tx_service_header + file_tx_service:
            fail(f"race-safe file-operation progress snapshot is missing: {token}")
    for token in ("FileProgress() const", "FileBusy() const"):
        if token not in coordinator_header_release:
            fail(f"transaction coordinator progress contract is missing: {token}")
    for token in ("FileOperationStatusLine", "complete files", "minutes remaining"):
        if token not in popup_status:
            fail(f"bottom status-bar file progress is missing: {token}")
    if "ID_TIMER_FILE_PROGRESS" not in app_support_header + navigation_timers + settings:
        fail("file-operation status line lacks a bounded UI refresh timer")

    history_ui = read(root, "src/ui/metadata_history_and_file_safety.cpp")
    for method in ("Undo", "Redo"):
        body = function_body(history_ui, f"void QuickSiftApplicationImpl::{method}")
        if "transactions_.SubmitFile" not in body or "FileTransactionMode::" not in body:
            fail(f"{method} does not submit guarded file history to the transaction service")

    windows_ops = read(root, "src/transactions/verified_file_operations_windows.cpp") + read(
        root, "src/transactions/verified_file_move_windows.cpp")
    for token in ("FILE_SHARE_READ", "FILE_FLAG_OPEN_REPARSE_POINT", "CopyFileExW",
                  "FilesAreByteIdentical", "FlushFileBuffers", "LockedRenameRequest",
                  "OpenHandlesAreByteIdenticalCancellable", "ERROR_NOT_SAME_DEVICE", "FileDispositionInfo",
                  "changeStamp", "contentFingerprint"):
        if token not in windows_ops: fail(f"locked-handle transfer safety is missing {token}")
    if "FilesAreByteIdenticalCancellable(source, destination)" not in windows_ops:
        fail("verified copy does not re-compare the final published destination")
    if "MOVEFILE_REPLACE_EXISTING" in windows_ops:
        fail("verified publication allows destination overwrite")

    metadata = read(root, "src/ui/metadata_history_and_file_safety.cpp")
    metadata_service = read(root, "src/transactions/metadata_transaction_service.cpp")
    metadata_execution = read(root, "src/transactions/metadata_transaction_execution.cpp")
    metadata_transaction = metadata_service + metadata_execution
    for token in ("transactions_.SubmitMetadata", "ConfigureMetadataTransactions",
                  "MetadataTransactionMode::UndoHistory",
                  "MetadataTransactionMode::RedoHistory"):
        if token not in metadata: fail(f"asynchronous metadata orchestration is missing {token}")
    for token in ("beginExclusive", "endExclusive", "cancellationRequested_",
                  "completed", "failureCount"):
        if token not in metadata_transaction:
            fail(f"metadata transaction service is missing {token}")
    if "ApplyMetadataSnapshot" in metadata:
        fail("metadata Undo/Redo regressed to synchronous UI-thread writes")
    if "~GateGuard() noexcept" not in metadata_execution or "catch (...)" not in metadata_execution:
        fail("metadata decoder-gate cleanup is not exception-contained")
    if "affected file was not marked complete" not in metadata_execution:
        fail("metadata per-item exceptions do not preserve truthful partial completion")
    metadata_run = function_body(metadata_service, "void MetadataTransactionService::Run() noexcept")
    if "completed.assign" in metadata_run:
        fail("metadata emergency recovery can erase truthful partial completion")
    if "SelectParallelHistoryItems" not in metadata:
        fail("metadata history partition does not conservatively retain missing completion flags")
    metadata_state = read(root, "src/core/metadata_state.cpp") + read(root, "src/core/metadata_state.h")
    catalog_policy = read(root, "src/core/catalog_policy.cpp")
    application_support = read(root, "src/app/application_support.cpp")
    for token in ("MetadataKnowledge", "MetadataPatch", "MetadataExpectedMatches",
                  "MakeReplayPatch", "ApplyMetadataPatch"):
        if token not in metadata_state:
            fail(f"field-specific authoritative metadata model is missing {token}")
    for token in ("metadataRevision", "pendingMetadataIndices_.push_front",
                  "MetadataStorageKind"):
        if token not in metadata:
            fail(f"metadata stale-read or storage-history contract is missing {token}")
    if "ReadPhotoMetadata(image)" not in application_support:
        fail("sidecar compare-and-swap does not use effective metadata")
    # Filters and search share one predicate engine (core/photo_predicate.cpp); the
    # Known-knowledge requirement lives there for rating/pick/label clauses and in
    # catalog_policy.cpp for the rating sort.
    photo_predicate = read(root, "src/core/photo_predicate.cpp")
    if catalog_policy.count("MetadataKnowledge::Known") < 2 or \
            photo_predicate.count("MetadataKnowledge::Known") < 3:
        fail("metadata filters or rating sort no longer require authoritative values")
    if "MatchesFilter(FactsOf(item)" not in catalog_policy:
        fail("metadata filters no longer evaluate through the shared predicate engine")
    if "intentionally keeps selection scoped to visible results" not in read(root, "USER_GUIDE.md"):
        fail("intentional visible-selection scope is not documented")

    application = read(root, "src/app/quicksift_application.cpp")
    chrome = read(root, "src/ui/main_window_chrome_and_messages.cpp")
    for token in ("SetCompletionSinks", "WM_APP_FILE_TRANSACTION_COMPLETION"):
        if token not in application + chrome: fail(f"file completion delivery is missing {token}")
    close_alerts = read(root, "src/ui/canvas_rendering_and_overlays.cpp")
    # Force quit (blocking-wait controller) is the close-with-pending-work path.
    shutdown_ui = chrome + close_alerts + read(root, "src/ui/blocking_wait_controller.cpp")
    for token in ("transactions_.RequestCloseAtSafeBoundary", "transactions_.CancelAll",
                  "transactions_.Stop", "WM_QUERYENDSESSION", "WM_ENDSESSION",
                  "transactions_.CancelCloseRequest"):
        if token not in shutdown_ui: fail(f"shutdown does not contain transaction coordinator action: {token}")
    # 0.9.5.0: close goes through the live blocking-wait dialog (Force quit / Wait).
    blocking_ui = read(root, "src/ui/blocking_wait_controller.cpp")
    for token in ("ShowBlockingWaitIfNeeded(quicksift::core::blocking_wait::Command::Close)", "Force quit", 'L"Wait"',
                  "BlockingWaitPrimary", "closingAfterTransactionCancellation_", "force_quit_abandoned"):
        if token not in chrome + close_alerts + app_internal_release + blocking_ui:
            fail(f"pending-file-operation close confirmation is missing: {token}")
    # Force quit (the only close-with-pending-work path) stops transactions at a safe
    # boundary; the never-raised CloseWithPendingOperations alert was removed in round 18.
    if "transactions_.RequestCloseAtSafeBoundary()" not in strip_cpp(function_body(blocking_ui,
            "void QuickSiftApplicationImpl::OnBlockingWaitPrimary(")):
        fail("Force quit does not cancel transactions at a safe boundary")
    if "CloseWithPendingOperations" in close_alerts + app_support_header:
        fail("the dead CloseWithPendingOperations alert action must not come back (close goes through the blocking-wait dialog)")
    history_reconcile = history_ui + close_alerts + app_support_header + settings
    for token in ("RelinquishUndoHistory", "RelinquishRedoHistory",
                  "RelinquishGuardedHistory", "OfferExternalChangeHistoryReconcile",
                  "HistoryEntryHasExternalIdentityDivergence", "identityDiverged",
                  "Relinquish history", "Keep history"):
        if token not in history_reconcile:
            fail(f"external-change history reconcile pathway is missing: {token}")
    metadata_tx_header = read(root, "src/transactions/metadata_transaction_service.h")
    metadata_tx_exec = read(root, "src/transactions/metadata_transaction_execution.cpp")
    metadata_sidecar = read(root, "src/app/application_support.cpp")
    metadata_embedded = read(root, "src/embedded_metadata.cpp")
    metadata_reconcile = (history_ui + close_alerts + app_support_header + settings +
                          metadata_tx_header + metadata_tx_exec + metadata_sidecar +
                          metadata_embedded)
    for token in ("RefreshMetadataFromDisk", "OfferExternalChangeMetadataReconcile",
                  "RefreshCatalogFromDiskAfterExternalMetadataConflict",
                  "externalConflict", "conflictCount", "Refresh from disk",
                  "Keep catalog", "changed outside QuickSift"):
        if token not in metadata_reconcile:
            fail(f"external-change metadata reconcile pathway is missing: {token}")
    completion_queue = read(root, "src/work/background_completion_queue.h")
    catalog_integration = read(root, "src/ui/catalog_loading_and_result_integration.cpp")
    if "DrainInto(std::deque<BackgroundCompletion>& destination) noexcept" not in completion_queue:
        fail("completion draining does not use the no-throw ownership-transfer API")
    if "pending.swap(queue_)" in completion_queue or "result.reserve(pending.size())" in completion_queue:
        fail("completion draining can lose committed results on allocation failure")
    for token in ("ScanCompletionStatus::Failed", "ScanCompletionStatus::Succeeded",
                  "AcknowledgeBatch", "QueueAppendTransaction", "PumpMetadataQueue"):
        if token not in catalog_integration:
            fail(f"catalog scan integration contract is missing {token}")

    framework_header = read(root, "src/ui/framework/macos_ui_framework.h")
    framework_controls = read(root, "src/ui/framework/macos_ui_framework.cpp")
    framework_gdi = read(root, "src/ui/framework/macos_ui_framework_gdi.cpp")
    framework_popup = read(root, "src/ui/framework/macos_ui_framework_popup.cpp")
    framework_d2d = read(root, "src/ui/framework/macos_ui_framework_d2d.cpp")
    framework_models = read(root, "src/ui/framework/ui_models.h")
    for token in ("CreateButton", "CreateTooltip", "PaintButton", "PaintTitleBar",
                  "PaintToast", "PaintAlert", "TrackDropdown", "PaintMediaCard",
                  "PopupMenuModel", "ToastPresenter", "AlertPresenter",
                  "ButtonHoverBlend", "EaseToward", "Smoothstep01"):
        if token not in framework_header + framework_models:
            fail(f"central UI framework contract is missing {token}")
    for implementation, token in ((framework_controls, "ButtonSubclassProc"),
                                  (framework_gdi, "PaintTitleBar"),
                                  (framework_popup, "TrackDropdown"),
                                  (framework_d2d, "PaintToast")):
        if token not in implementation:
            fail(f"central UI framework implementation is missing {token}")
    if "MacOsUiFramework uiFramework_" not in app_internal_header:
        fail("the application does not own one central UI framework instance")

    feature_ui_files = [path for path in (root / "src/ui").glob("*.cpp")
                        if path.name != "ui_design_system.cpp"]
    component_paint = re.compile(
        r"(?:Fill|Draw)RoundedRect(?:angle|Gp)?\s*\(|\bDrawTextW\s*\(|"
        r"\b(?:FillRect|FrameRect|RoundRect|TextOutW|MoveToEx|LineTo|Polygon|Ellipse)\s*\(")
    offenders = []
    direct_creation = {}
    for path in feature_ui_files:
        stripped = strip_cpp(path.read_text(encoding="utf-8"))
        if component_paint.search(stripped):
            offenders.append(path.relative_to(root).as_posix())
        count = len(re.findall(r"\bCreateWindowExW?\s*\(", stripped))
        if count:
            direct_creation[path.name] = count
    if offenders:
        fail("feature modules bypass the central component renderer: " +
             ", ".join(sorted(offenders)))
    allowed_top_level_creation = {
        "app_theme_documents_and_localization.cpp": 1,
        "main_window_chrome_and_messages.cpp": 1,
    }
    if direct_creation != allowed_top_level_creation:
        fail("child controls bypass central creation or an unexpected top-level window appeared: " +
             repr(direct_creation))
    controls_ui = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    canvas_ui = read(root, "src/ui/canvas_rendering_and_overlays.cpp")
    document_ui = read(root, "src/ui/app_theme_documents_and_localization.cpp") + read(
        root, "src/ui/document_and_menu_models.cpp")
    popup_ui = read(root, "src/ui/popup_menus_commands_and_folder_tree.cpp")
    settings_ui = read(root, "src/ui/settings_filters_and_file_commands.cpp")
    for token in ("uiFramework_.CreateButton", "uiFramework_.PaintButton",
                  "uiFramework_.PaintPanel"):
        if token not in controls_ui: fail(f"main controls bypass the UI framework: {token}")
    for token in ("uiFramework_.PaintToast", "uiFramework_.PaintAlert",
                  "uiFramework_.PaintMediaCard", "uiFramework_.PaintOverlayLabel"):
        if token not in canvas_ui: fail(f"canvas components bypass the UI framework: {token}")
    for token in ("uiFramework_.CreateButton", "uiFramework_.CreateTooltip",
                  "state->framework->PaintButton", "state->framework->PaintPanel"):
        if token not in document_ui: fail(f"document UI bypasses the UI framework: {token}")
    if "uiFramework_.TrackDropdown" not in popup_ui:
        fail("dropdown menus do not route through the central UI framework")
    if "GetMessageW(&message, menu, 0, 0)" not in framework_popup or \
            "GetMessageW(&message, nullptr" in framework_popup:
        fail("dropdown popup can re-enter unrelated owner-window message handlers")
    if "TrackDropdownMenu" not in settings_ui or "std::vector<MenuItem>" not in settings_ui:
        fail("feature menus do not declare central framework MenuItem models")
    for legacy in ("GlassButtonSubclassProc", "kGlassButtonHotProperty",
                   "PopupMenuRuntime", "PopupMenuWndProc", "DrawGlassMenuItem",
                   "MenuVisualItem", "TrackGlassMenu"):
        if legacy in app_internal_header + controls_ui + chrome + popup_ui + settings_ui:
            fail(f"legacy hand-painted UI path remains: {legacy}")

    catalog_header = read(root, "src/core/catalog_store.h")
    history_header = read(root, "src/core/history_store.h")
    selection_header = read(root, "src/core/selection_store.h")
    if ("CatalogStore" not in catalog_header or "HistoryStore" not in history_header or
            "SelectionStore" not in selection_header):
        fail("catalog/history/selection ownership services are missing")
    for forbidden_api in ("VisibleIndices()", "VisiblePositions()",
                          "UndoEntries()", "RedoEntries()", "MutablePhotoAt"):
        if forbidden_api in catalog_header + history_header:
            fail(f"an invariant-owning store exposes mutable backing storage: {forbidden_api}")
    for legacy_state in ("allPathIndex_", "allPhotos_", "visiblePhotoIndices_",
                         "visiblePositionByCatalogIndex_", "undoHistory_", "redoHistory_",
                         "selected_", "anchorIndex_"):
        if legacy_state in app_internal_header:
            fail(f"the application still owns legacy store state: {legacy_state}")
    for token in ("SetVisibleOrder", "ReplacePath", "AppendBatch", "CompleteReplay",
                  "EstimateEntryBytes", "RecordNew", "Retain", "SetAnchor"):
        if token not in catalog_header + history_header + selection_header:
            fail(f"store invariant API is missing: {token}")

    file_service_header = read(root, "src/transactions/file_transaction_service.h")
    file_service = read(root, "src/transactions/file_transaction_service.cpp")
    metadata_service_header = read(root, "src/transactions/metadata_transaction_service.h")
    metadata_service = read(root, "src/transactions/metadata_transaction_service.cpp")
    metadata_execution = read(root, "src/transactions/metadata_transaction_execution.cpp")
    metadata_transaction = metadata_service + metadata_execution
    coordinator = read(root, "src/transactions/transaction_coordinator.cpp")
    if "std::unique_ptr<VerifiedFileOperations>" not in file_service_header:
        fail("the file transaction service does not inject its verified backend")
    for name, header, implementation in (("file", file_service_header, file_service),
                                          ("metadata", metadata_service_header, metadata_service)):
        if ": thread_(" in implementation or "thread_ = std::thread" not in implementation:
            fail(f"the {name} transaction worker can start before member construction")
        if header.rfind("std::thread thread_") < header.rfind("stopping_"):
            fail(f"the {name} transaction thread is not declared after observed state")
    for token in ("SubmitFile", "SubmitMetadata", "CancelCloseRequest",
                  "CancelAll", "Stop"):
        if token not in coordinator:
            fail(f"transaction coordinator contract is missing: {token}")
    for header, implementation in ((file_service_header, file_service),
                                   (metadata_service_header, metadata_service)):
        if "shared_ptr<const std::function<void()>>" not in header or "(*sink)()" not in implementation:
            fail("a transaction worker can allocate while copying its completion callback")
    if "shared_ptr<const MetadataTransactionCallbacks>" not in metadata_service_header:
        fail("metadata callbacks are copied through an allocating std::function path on the worker")
    if "SetCancellationSource(&cancellationRequested_)" not in file_service:
        fail("long-running verified file operations do not receive cancellation")

    embedded_metadata = read(root, "src/embedded_metadata.cpp")
    text_io = read(root, "src/app/application_text_io.cpp")
    for token in ("PixelEssenceHash", "LockedRenameRequest", "MarkLockedFileForDeletion"):
        if token not in embedded_metadata:
            fail(f"embedded metadata publication hardening is missing {token}")
    for token in ("LockedRenameRequest", "FileHandleMatchesBytes",
                  "publishTemporary.Apply", "MarkLockedFileForDeletion"):
        if token not in text_io:
            fail(f"text/sidecar publication hardening is missing {token}")

    review_model = read(root, "src/review/review_state_model.cpp") + read(root, "src/review/review_state_model.h")
    review_async = read(root, "src/review/review_async_policy.cpp") + read(root, "src/review/review_async_policy.h")
    view_policy = read(root, "src/review/view_transform_policy.cpp")
    view_state = read(root, "src/ui/view_state_controller.cpp")
    navigation = read(root, "src/ui/navigation_input_and_session.cpp")
    app_internal = app_internal_text(root)
    worker = read(root, "src/work/background_work_engine.cpp")
    face_policy = read(root, "src/core/face_policy.cpp")
    for token in ("ZoomViewAt", "PanView", "physicalScale", "visibleSourceWidth",
                  "visibleSourceHeight"):
        if token not in view_policy:
            fail(f"pane-aware view-transform policy is missing: {token}")
    for token in ("IndependentPaneState", "SetSyncCompareView",
                  "DisableFaceLockPreservingViews", "UpdateThumbnailViewport",
                  "IsThumbnailPathDesired", "ActivePath", "ReplaceComparePath", "FreshFitView",
                  "independentPanes_"):
        if token not in review_model:
            fail(f"coordinated review-state contract is missing: {token}")
    for token in ("ClassifyPostedResult", "NavigationInvalidatesPostedResult",
                  "IsStaleThumbnailViewport"):
        if token not in review_async:
            fail(f"review async-admission contract is missing: {token}")
    for token in ("DisableFaceLockPreservingViews", "ViewAreaForPath",
                  "ResolveViewForPath"):
        if token not in view_state + review_model:
            fail(f"view-state/FaceLock adapter contract is missing: {token}")
    for token in ("HitCompareSlot(x, y)", "RecenterFaceLockForPath",
                  "AdvanceReviewNavigationEpoch", "kFaceSharpnessDecodeSize"):
        if token not in navigation + view_state + worker:
            fail(f"zoom, comparison, or face-analysis regression guard is missing: {token}")
    for forbidden in ("compareHits_", "independentViews_", "independentFaceOffsets_",
                      "currentPath_", "focusPath_", "viewZoom_", "viewCenterX_",
                      "viewCenterY_", "viewRotation_", "thumbScroll_",
                      "thumbMaxScroll_", "navigationEpoch_", "thumbnailViewportEpoch_"):
        if forbidden in app_internal:
            fail(f"legacy split review-state authority remains in application object: {forbidden}")
    if "RefreshThumbnailPrefetchQueues" in viewport_controller + read(root, "src/work/background_performance_controller.cpp"):
        fail("worker still generates thumbnail viewport state instead of mirroring the review model")
    if "worker_.IsThumbnailPathCurrent" in read(root, "src/ui/catalog_loading_and_result_integration.cpp"):
        fail("UI result admission consults worker mirror instead of authoritative review state")
    if "result->faceBlurScanned = sharpness.scanned" not in worker:
        fail("small-face sharpness is incorrectly marked complete without analysis")
    if "FaceAnchorComesBefore" not in face_policy:
        fail("primary-face selection lacks deterministic tie breaking")
    for token in ("RankFacesForAnchor", "MatchFaceSelection", "HitTestFaceBoxes",
                  "kFaceClickFillFraction", "IsNoiseFace"):
        if token not in face_policy + read(root, "src/core/face_policy.h"):
            fail(f"multi-face FaceLock policy is missing: {token}")
    face_quality = read(root, "src/core/face_quality_policy.cpp") + read(root, "src/core/face_quality_policy.h")
    for token in ("AnalyzeFaceQualityBgra", "kFaceQualityAnalysisVersion", "FaceQualityThresholds",
                  "RequiredFaceQualityDecodeEdge", "FaceQualityFlagged"):
        if token not in face_quality:
            fail(f"per-face quality policy is missing: {token}")
    for token in ("AnalyzeFaceQualitiesBgra", "core::RankFacesForAnchor", "faceSelectionKnown"):
        if token not in worker:
            fail(f"worker multi-face analysis is missing: {token}")
    if "ResolveTargetFaceIndex" not in view_state or "FrameSourceRect" not in view_state:
        fail("FaceLock target/click-to-frame adapter is missing")
    if "SourceToScreen" not in navigation:
        fail("FaceLock wheel pivot must use the resolved on-screen face position")

    face_retry = read(root, "src/core/face_detection_policy.cpp")
    face_controller = read(root, "src/ui/face_analysis_controller.cpp")
    face_detector = read(root, "src/face_detector.cpp")
    catalog_integration = read(root, "src/ui/catalog_loading_and_result_integration.cpp")
    for token in ("MaximumTransientFailures", "CapabilityRefreshDue",
                  "AllowExplicitRetry", "Clock::time_point::max"):
        if token not in face_retry + read(root, "src/core/face_detection_policy.h"):
            fail(f"bounded face-analysis retry policy is missing: {token}")
    for token in ("RefreshFaceDetectorCapability", "EnqueueFaceAnalysis",
                  "HandleFaceAnalysisOutcome", "EnableWindow"):
        if token not in face_controller:
            fail(f"face-detector capability controller is missing: {token}")
    if "worker_.EnqueueFace" in navigation + read(root, "src/ui/viewport_prefetch_controller.cpp") + catalog_integration:
        fail("face jobs bypass the centralized capability/backoff scheduling gate")
    for token in ("QueryFaceDetectorCapability", "FaceAnalysisOutcome::Unavailable",
                  "gThreadFaceDetector = nullptr"):
        if token not in face_detector:
            fail(f"face-detector adapter failure handling is missing: {token}")
    if "HandleFaceAnalysisOutcome(*result)" not in catalog_integration:
        fail("face-analysis failures are not reported back to the retry policy")

    for document in ("README.md", "DEVELOPER_GUIDE.md", "ARCHITECTURE.md", "TESTING.md"):
        if "CODE_GUIDE.md" not in read(root, document):
            fail(f"{document} does not link to CODE_GUIDE.md")

    verify_localization(root)
    verify_polish_contracts(root)
    verify_ui_polish_contracts(root)
    verify_animation_contracts(root)
    verify_pane_frost_and_overlay_contracts(root)
    verify_pane_scroll_paint_contracts(root)
    verify_sidebar_lag_contracts(root)
    verify_hover_and_smooth_scroll_contracts(root)
    verify_left_pane_motion_contracts(root)
    verify_first_pane_paint_contracts(root)
    verify_worker_lifetime_contracts(root)
    verify_diagnostic_retention_contracts(root)
    verify_dead_image_source_cache_removed(root)
    verify_title_layout_contracts(root)
    verify_app_state_split_contracts(root)
    verify_session_log_browser_contracts(root)
    verify_build_failure_help_contracts(root)
    verify_log_and_continue_contracts(root)
    verify_layout_constants_contracts(root)
    verify_view_load_contracts(root)
    verify_filmstrip_contracts(root)
    verify_ci_workflow_contracts(root)
    verify_vcpkg_overlay_contracts(root)


CI_WORKFLOW_TOKENS = (
    "workflow_dispatch:",
    "pull_request:",
    "branches: [main]",
    "contents: read",
    "cancel-in-progress: true",
    "windows-latest",
    "./scripts/build.ps1 -Configuration Release -VerifyBinary -NoBootstrapVcpkg",
    "VCPKG_BINARY_SOURCES=clear;files,",
    "actions/cache/restore@v6",
    "actions/cache/save@v6",
    "python scripts/verify-source-portable.py",
    "./scripts/verify-source.ps1",
    "python scripts/check-localization.py --self-test",
    "python scripts/run-portable-checks.py",
    "CXX: g++-14",
    "actions/upload-artifact@v7",
    "if: failure()",
    "git clone https://github.com/microsoft/vcpkg.git $env:VCPKG_ROOT",
    "--is-shallow-repository",
    "remote.origin.promisor",
    "GIT_NO_LAZY_FETCH",
    "quicksift-build-logs",
    "./scripts/check-build-failure-help.ps1",
)


def verify_ci_workflow_contracts(root: Path) -> None:
    """0.9.6.0: .github/workflows/ci.yml runs the documented Windows Release build
    and every portable gate (both verifiers, localization + self-test, all check
    programs through scripts/run-portable-checks.py) with read-only permissions."""
    workflow = read(root, ".github/workflows/ci.yml")
    for token in CI_WORKFLOW_TOKENS:
        if token not in workflow:
            fail(f"CI workflow is missing: {token.strip()}")
    if not re.search(r"^\s*(?:run:\s*)?python scripts/check-localization\.py\s*$", workflow, re.MULTILINE):
        fail("CI workflow is missing: python scripts/check-localization.py")
    if re.search(r"^permissions:\s*write-all|:\s*write\s*$", workflow, re.MULTILINE):
        fail("CI workflow must stay least-privilege (no write permissions)")
    if re.search(r"uses:\s*[^@\s]+\s*$", workflow, re.MULTILINE):
        fail("CI workflow actions must be pinned to a version")
    # Run 45102593119: a blobless vcpkg clone left the baseline/versioned port trees
    # on the remote and every port failed. vcpkg clones must carry full history.
    shallow_clone = r"git\s+clone\b[^\n]*--(?:depth|filter|single-branch|shallow-)"
    if re.search(shallow_clone, workflow):
        fail("CI must clone vcpkg with full history (no --depth/--filter/--single-branch)")
    if re.search(r"'clone'[^\n]*'--(?:depth|filter|single-branch|shallow-)", read(root, "scripts/build.ps1")):
        fail("scripts/build.ps1 must clone vcpkg with full history (no --depth/--filter/--single-branch)")
    if re.search(r"if-no-files-found:\s*ignore", workflow):
        fail("CI log uploads must warn when nothing was collected")
    runner = read(root, "scripts/run-portable-checks.py")
    for token in ('glob("*.cpp")', "libQuickSiftCore.a", "src/localization.cpp", "QS_WARNINGS_AS_ERRORS=ON"):
        if token not in runner:
            fail(f"scripts/run-portable-checks.py is missing: {token}")



DAV1D_OVERLAY_SHA512 = ("8d976b93135213d41385c20205475269a6826a68ebfd716c4d9a7a3ff2a79703"
                        "e8df0573e43207c81b5db44807d2721db18ec84c0fc6bef98efab86a2cccb6cc")


def verify_vcpkg_overlay_contracts(root: Path) -> None:
    """0.9.6.0 CI run 45105180368: MSVC 19.52 (VS 2026 18.12) rejects dav1d 1.5.3's compat
    <stdatomic.h> (C7780 on __has_include_next). vcpkg_overlay_ports/dav1d is the baseline
    port plus upstream commit a34e0685, and a vcpkg port BUILD_FAILED is explained by naming
    the port and its log, not as a missing Windows SDK. Parity: verify-source.ps1."""
    overlay = "vcpkg_overlay_ports/dav1d"
    for name in ("portfile.cmake", "vcpkg.json", "usage", "msvc-has-include-next.patch"):
        if not (root / overlay / name).is_file():
            fail(f"missing vcpkg overlay port file: {overlay}/{name}")
    portfile = read(root, f"{overlay}/portfile.cmake")
    for token in ("REPO videolan/dav1d", 'REF "${VERSION}"', f"SHA512 {DAV1D_OVERLAY_SHA512}",
                  "PATCHES", "msvc-has-include-next.patch"):
        if token not in portfile:
            fail(f"{overlay}/portfile.cmake is missing: {token}")
    manifest = json.loads(read(root, f"{overlay}/vcpkg.json"))
    if manifest.get("name") != "dav1d" or manifest.get("version") != "1.5.3":
        fail(f"{overlay}/vcpkg.json must stay dav1d 1.5.3 (the version pinned by the builtin-baseline)")
    patch = read(root, f"{overlay}/msvc-has-include-next.patch")
    for token in ("+++ b/include/compat/msvc/stdatomic.h", "+#ifndef __has_include_next",
                  "+#define __has_include_next(x) 0", " #if defined(__clang__) && __has_include_next(<stdatomic.h>)"):
        if token not in patch:
            fail(f"{overlay}/msvc-has-include-next.patch is missing: {token}")
    if any(ord(ch) > 127 for ch in patch):
        fail(f"{overlay}/msvc-has-include-next.patch must stay ASCII")
    verify_zlib_overlay_contracts(root)
    if "vcpkg_overlay_ports/**/*.patch -text" not in read(root, ".gitattributes"):
        fail(".gitattributes must keep vcpkg overlay patches byte-for-byte (vcpkg_overlay_ports/**/*.patch -text)")
    if "-DVCPKG_OVERLAY_PORTS=$(Join-Path $SourceDir 'vcpkg_overlay_ports')" not in read(root, "scripts/build.ps1"):
        fail("scripts/build.ps1 must pass vcpkg_overlay_ports to vcpkg")
    helper = read(root, "scripts/build-failure-help.ps1")
    for token in ("$script:QuickSiftVcpkgPortFailurePattern", "function Get-QuickSiftVcpkgPortFailureRule",
                  "Update-QuickSiftVcpkgPortFailure $Line", "KeepOverPortFailure", "MSB8036"):
        if token not in helper:
            fail(f"build failure helper is missing: {token}")
    if re.search(r"New-QuickSiftFailureRule '\(\?i\)Windows SDK\|", helper):
        fail("the missing-SDK explanation must match real SDK-not-found errors, not any line that mentions the SDK")
    check = read(root, "scripts/check-build-failure-help.ps1")
    for token in (". $HelperPath", "error: building dav1d:x64-windows-static failed with: BUILD_FAILED",
                  "-- Generating headers for Windows SDK", "MSB8036"):
        if token not in check:
            fail(f"scripts/check-build-failure-help.ps1 is missing: {token}")


ZLIB_OVERLAY_SHA512 = ("16fea4df307a68cf0035858abe2fd550250618a97590e202037acd18a666f57a"
                       "fc10f8836cbbd472d54a0e76539d0e558cb26f059d53de52ff90634bbf4f47d4")


def verify_zlib_overlay_contracts(root: Path) -> None:
    """0.9.6.0: vcpkg_overlay_ports/zlib is upstream vcpkg's zlib 1.3.2#3 port (git-tree
    ee4b8b34, microsoft/vcpkg#54826), which carries upstream zlib commit df84af25: the
    non-blocking gzwrite buffer overflow, CVE-2026-85091 (vcpkg also lists CVE-2026-76844).
    The pinned baseline only has 1.3.2#1. Parity: verify-source.ps1."""
    overlay = "vcpkg_overlay_ports/zlib"
    for name in ("portfile.cmake", "vcpkg.json", "usage", "vcpkg-cmake-wrapper.cmake",
                 "0001-no-version-script-on-ohos.patch", "CVE-2026-76844.patch"):
        if not (root / overlay / name).is_file():
            fail(f"missing vcpkg overlay port file: {overlay}/{name}")
    portfile = read(root, f"{overlay}/portfile.cmake")
    for token in ("REPO madler/zlib", "REF v${VERSION}", f"SHA512 {ZLIB_OVERLAY_SHA512}",
                  "0001-no-version-script-on-ohos.patch", "CVE-2026-76844.patch"):
        if token not in portfile:
            fail(f"{overlay}/portfile.cmake is missing: {token}")
    manifest = json.loads(read(root, f"{overlay}/vcpkg.json"))
    if manifest.get("name") != "zlib" or manifest.get("version") != "1.3.2" or manifest.get("port-version") != 3:
        fail(f"{overlay}/vcpkg.json must stay zlib 1.3.2 port-version 3 (the vcpkg port with the gzwrite CVE fix)")
    patch = read(root, f"{overlay}/CVE-2026-76844.patch")
    for token in ("CVE-2026-85091", "+++ b/gzwrite.c", "+                state->strm.avail_in = 0;",
                  "+                state->strm.next_in = state->in;"):
        if token not in patch:
            fail(f"{overlay}/CVE-2026-76844.patch is missing: {token}")
    if any(ord(ch) > 127 for ch in patch):
        fail(f"{overlay}/CVE-2026-76844.patch must stay ASCII")

def verify_localization(root: Path) -> None:
    """Runs scripts/check-localization.py (self-test first, then the tree)."""
    script = root / "scripts" / "check-localization.py"
    if not script.exists():
        fail("scripts/check-localization.py is missing")
    spec = importlib.util.spec_from_file_location("quicksift_check_localization", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        self_test = module.self_test()
        status = module.run(root)
    if self_test != 0:
        fail("localization checker self-test failed:\n" + buffer.getvalue())
    if status != 0:
        fail("localization check failed:\n" + buffer.getvalue())


def verify_polish_contracts(root: Path) -> None:
    """0.9.4.0 polish-pass contracts (priority model, write lane, logging)."""
    log = read(root, "src/diagnostics/diagnostic_log.cpp")
    if "FlushDiskQueueLocked" in log:
        fail("diagnostic log still writes to disk while holding the producer lock")
    for token in ("DrainToDisk", "streamMutex", "SubsystemStateText", "Level::Critical"):
        if token not in log:
            fail(f"non-blocking diagnostic log contract is missing: {token}")
    service = read(root, "src/transactions/metadata_transaction_service.cpp")
    for token in ("SubmitUrgent", "WriteWithRetry", "SkipWaiting"):
        if token not in service + read(root, "src/transactions/metadata_transaction_execution.cpp"):
            fail(f"metadata write lane is missing: {token}")
    lane = read(root, "src/ui/metadata_write_lane_controller.cpp")
    for token in ("QueueMetadataEdit", "FlushPendingMetadataEdits", "PollMetadataWriteLane",
                  "RetryInUseMetadataChanges", "SkipInUseMetadataChanges"):
        if token not in lane:
            fail(f"metadata write-lane controller is missing: {token}")
    engine = read(root, "src/work/background_work_engine.cpp")
    for token in ("ViewForegroundActiveLocked", "SearchPausesBackgroundAnalysis"):
        if token not in engine:
            fail(f"background engine priority admission is missing: {token}")
    localization = read(root, "src/localization.cpp")
    if "std::stable_sort(built.fragments.begin()" not in localization:
        fail("Localizer fragments are not applied longest-first")
    for check in ("write_lane_checks.cpp", "priority_policy_checks.cpp", "lock_order_checks.cpp",
                  "localization_checks.cpp", "metadata_progress_checks.cpp", "ui_state_checks.cpp",
                  "raw_preview_checks.cpp", "search_query_checks.cpp", "jpeg_xmp_checks.cpp",
                  "sidecar_write_checks.cpp", "lifecycle_checks.cpp", "view_load_checks.cpp",
                  "filmstrip_checks.cpp", "xmp_interop_checks.cpp", "keyboard_shortcut_checks.cpp",
                  "pane_scroll_checks.cpp", "sidebar_paint_checks.cpp", "smooth_scroll_checks.cpp",
                  "left_pane_motion_checks.cpp"):
        if not (root / "scripts" / "checks" / check).exists():
            fail(f"portable check program is missing: scripts/checks/{check}")


def verify_ui_polish_contracts(root: Path) -> None:
    """0.9.4.0 UI polish contracts (design tokens, glass, accessibility, motion)."""
    tokens = read(root, "src/ui/ui_design_tokens.h")
    for token in ("kRadiusSmall", "kRadiusXLarge", "kSpace5", "kMotionFastMs", "kMotionStandardMs",
                  "kMotionSlowMs", "EaseOutCubic", "StepToward", "GlassMaterial", "VisualEffects"):
        if token not in tokens:
            fail(f"design tokens are missing {token}")
    if "src/ui/ui_design_tokens.h" not in read(root, "CMakeLists.txt"):
        fail("ui_design_tokens.h is not registered in CMake")
    design = read(root, "src/ui/ui_design_system.cpp")
    for token in ("SPI_GETHIGHCONTRAST", "SPI_GETCLIENTAREAANIMATION", "EnableTransparency",
                  "ResolveThemePalette", "HighContrastPalette", "ApplyAccentToPalette", "UiFontFamily"):
        if token not in design:
            fail(f"design system accessibility/accent contract is missing {token}")
    framework = read(root, "src/ui/framework/macos_ui_framework.cpp")
    if "ApplyWindowChrome" not in framework or "ClearButtonHot" not in framework or \
            "GetCaretBlinkTime" not in framework:
        fail("framework window-chrome / button hot-state / caret contract is missing")
    d2d = read(root, "src/ui/framework/macos_ui_framework_d2d.cpp")
    for token in ("PaintGlassSurface", "SnapToDevicePixels", "PaintFocusRing"):
        if token not in d2d:
            fail(f"glass renderer is missing {token}")
    # DWM attributes are owned by MacOsUiFramework::ApplyWindowChrome only.
    offenders = []
    for path in (root / "src").rglob("*.cpp"):
        if path.name == "macos_ui_framework.cpp":
            continue
        if re.search(r"\bDwmSetWindowAttribute\s*\(", strip_cpp(path.read_text(encoding="utf-8"))):
            offenders.append(path.relative_to(root).as_posix())
    if offenders:
        fail("DWM window attributes set outside ApplyWindowChrome: " + ", ".join(sorted(offenders)))
    theme = strip_cpp(read(root, "src/ui/app_theme_documents_and_localization.cpp"))
    apply_theme = theme[theme.find("void QuickSiftApplicationImpl::ApplyTheme()"):]
    if apply_theme.count("RDW_UPDATENOW") != 1:
        fail("ApplyTheme must flush with exactly one RDW_UPDATENOW")
    messages = read(root, "src/ui/main_window_chrome_and_messages.cpp")
    for token in ("SIZE_MINIMIZED", "WM_SETTINGCHANGE", "WM_DWMCOLORIZATIONCOLORCHANGED", "lastFocusedChild_"):
        if token not in messages:
            fail(f"main window message contract is missing {token}")
    if not (root / "scripts" / "checks" / "design_tokens_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/design_tokens_checks.cpp")
    if not (root / "docs" / "DESIGN_SYSTEM.md").exists():
        fail("docs/DESIGN_SYSTEM.md is missing")


def verify_pane_frost_and_overlay_contracts(root: Path) -> None:
    """0.9.4.0 bug-fix round: frosted, flicker-free left pane; search field; toast wrap."""
    cmake = read(root, "CMakeLists.txt")
    for token in ("src/ui/framework/ui_frost.cpp", "src/ui/framework/ui_frost.h"):
        if token not in cmake:
            fail(f"{token} is not registered in CMake")
    if not (root / "scripts" / "checks" / "overlay_and_frost_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/overlay_and_frost_checks.cpp")
    pane = strip_cpp(read(root, "src/ui/main_window_controls_layout_and_painting.cpp"))
    # Backdrop z-slot: above the canvas. hWndInsertAfter = canvas_ puts it BELOW the canvas.
    if re.search(r"SetWindowPos\s*\(\s*flyoutBackdrop_\s*,\s*canvas_\b", pane) or \
            re.search(r"insertAfter\s*=\s*canvas_\s*\?", pane):
        fail("left-pane backdrop must be inserted ABOVE the canvas (LeftPaneBackdropInsertAfter), not after it")
    if "LeftPaneBackdropInsertAfter()" not in pane:
        fail("left-pane backdrop placement must use LeftPaneBackdropInsertAfter")
    # Round 19: LayoutControls' section helpers sit directly above it, starting
    # at PlacePaneChild; the pre-scroll window covers them and LayoutControls.
    layout = pane[pane.find("void QuickSiftApplicationImpl::PlacePaneChild("):]
    layout = layout[:layout.find("closeFlyoutLayout();")]
    if "HideAllLeftPaneSectionContent()" in layout or "HideLeftPaneSectionContentExcept(" not in layout:
        fail("LayoutControls must hide only the inactive pane sections (no hide-all/re-show churn)")
    erase = pane[pane.find("void QuickSiftApplicationImpl::EraseLeftPaneBackdropFully()"):]
    erase = erase[:erase.find("\n    }")]
    if "RDW_ERASE" in erase or "RDW_UPDATENOW" in erase:
        fail("EraseLeftPaneBackdropFully must only invalidate (no erase pass, no UPDATENOW)")
    backdrop_proc = pane[pane.find("FlyoutBackdropSubclassProc(HWND hwnd"):]
    backdrop_proc = backdrop_proc[:backdrop_proc.find("LibraryListSubclassProc(HWND hwnd")]
    if "PaintSolidSurface" in backdrop_proc:
        fail("the backdrop must not paint in WM_ERASEBKGND (solid erase frame before the frost)")
    if "PaintItemBuffered" not in pane or "IsLeftPaneSurface" not in pane:
        fail("left-pane owner-draw surfaces must paint buffered over the frost (PaintItemBuffered)")
    list_spec = pane[pane.find("libraryListSpec.style"):]
    list_spec = list_spec[:list_spec.find(";")]
    if "WS_VSCROLL" in list_spec:
        fail("the library list must not use the native scrollbar (white strip); use the overlay scrollbar")
    if "MaybeCaptureLeftPaneFrost" not in read(root, "src/ui/canvas_rendering_and_overlays.cpp"):
        fail("Render must feed the left-pane frost (MaybeCaptureLeftPaneFrost)")
    d2d = read(root, "src/ui/framework/macos_ui_framework_d2d.cpp")
    toast = d2d[d2d.find("void MacOsUiFramework::PaintToast"):d2d.find("float MacOsUiFramework::DevicePixelDip")]
    if "ComputeToastGeometry" not in toast or "SetMaxWidth" in toast:
        fail("PaintToast must size the body from ComputeToastGeometry and never re-wrap the measured layout")
    if "ComputeAlertCardGeometry" not in d2d:
        fail("PaintAlert must size the card from ComputeAlertCardGeometry")
    field = d2d[d2d.find("void MacOsUiFramework::PaintFloatingField"):]
    field = field[:field.find("void MacOsUiFramework::PaintAlert")]
    if "glass.sheen = false" not in field:
        fail("the search field body must be flat (no sheen) so the native input child matches it")


def verify_animation_contracts(root: Path) -> None:
    """0.9.4.0 central animation system: one Animator, presets, no ad-hoc timers/tweens."""
    header = read(root, "src/ui/framework/ui_animation.h")
    for token in ("class Animator", "AnimateTo", "Tick(", "FinishAll", "SetActivationHook",
                  "DropDownReveal", "PopScale", "SlideFade", "Crossfade", "Toggle", "SpringLite"):
        if token not in header:
            fail(f"animation system is missing {token}")
    cmake = read(root, "CMakeLists.txt")
    for token in ("src/ui/framework/ui_animation.cpp", "src/ui/framework/ui_animation.h"):
        if token not in cmake:
            fail(f"{token} is not registered in CMake")
    # Every dropdown anchor draws the popup chevron (single registry).
    ids_header = read(root, "src/ui/ui_command_ids.h")
    registry = re.search(r"kPopupMenuButtonIds\{(.*?)\};", ids_header, re.S)
    registered = set(re.findall(r"ID_[A-Z0-9_]+", registry.group(1))) if registry else set()
    for path in (root / "src" / "ui").rglob("*.cpp"):
        for anchor_id in re.findall(r"TrackDropdownMenu\(controls_\[(ID_[A-Z0-9_]+)\]", strip_cpp(path.read_text(encoding="utf-8", errors="replace"))):
            if anchor_id not in registered:
                fail(f"{anchor_id} opens a dropdown but is missing from kPopupMenuButtonIds (no chevron)")
    # Filter menus must not read files or the cache on the UI thread (0.9.5.0).
    filters = strip_cpp(read(root, "src/ui/settings_filters_and_file_commands.cpp"))
    hydrate = re.search(r"HydrateMetadataForFilters\(\)\s*\{(.*?)\n    \}", filters, re.S)
    if not hydrate:
        fail("HydrateMetadataForFilters is missing")
    elif re.search(r"CreateFileW|ReadFile|ReadExifHeaderFacts|LookupCameraSettings|UpdateCameraSettings", hydrate.group(1)):
        fail("HydrateMetadataForFilters performs I/O on the UI thread; queue it with QueueFactHydration")
    for token in ("FilterValues().", ):
        if token not in filters:
            fail("filter menus must read the incremental CatalogStore::FilterValues() index")
    if re.search(r"Show(Iso|Aperture|Focal|Shutter|Camera|Hour|Date)FilterMenu\(\)\s*\{[^}]*?PhotoCount\(\)", filters, re.S):
        fail("a filter menu scans the whole catalog; use CatalogStore::FilterValues()")
    if not (root / "scripts" / "checks" / "filter_index_and_queue_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/filter_index_and_queue_checks.cpp")
    if not (root / "scripts" / "checks" / "hydrated_facts_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/hydrated_facts_checks.cpp")
    if not (root / "scripts" / "checks" / "animation_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/animation_checks.cpp")
    framework = read(root, "src/ui/framework/macos_ui_framework.cpp")
    for token in ("TickAnimations", "SyncOverlayTransitions", "FadeOutAndDestroyWindow", "ShutdownAnimations"):
        if token not in framework:
            fail(f"framework animation driver is missing {token}")
    # The framework's only timers are the caret blink and the dropdown maintenance pump.
    framework_code = strip_cpp(framework)
    if re.search(r"\bSetTimer\s*\((?![^;]*kD2DTextInputTimer)", framework_code):
        fail("macos_ui_framework.cpp creates a timer other than the caret blink (hover/animation timers belong to the Animator)")
    popup = strip_cpp(read(root, "src/ui/framework/macos_ui_framework_popup.cpp"))
    if len(re.findall(r"\bSetTimer\s*\(", popup)) != 1 or "kPopupMaintenanceTimerId" not in popup:
        fail("the dropdown may only own its maintenance timer (reveal frames are pumped by its loop)")
    # Feature code never owns tweens, easing math, window fades or animation timers.
    banned = re.compile(r"\b(?:StepToward|EaseToward|Smoothstep01|EaseOutCubic|EaseInOutCubic|"
                        r"AnimateWindow|SetLayeredWindowAttributes)\s*\(")
    timer_call = re.compile(r"\b(?:SetTimer|StartUiTimer)\s*\(\s*(?:hwnd_\s*,\s*)?(ID_TIMER_[A-Z_]+)")
    offenders = []
    timer_offenders = []
    feature_files = list((root / "src/ui").glob("*.cpp")) + list((root / "src/app").glob("*.cpp"))
    for path in feature_files:
        code = strip_cpp(path.read_text(encoding="utf-8"))
        if banned.search(code):
            offenders.append(path.relative_to(root).as_posix())
        for match in timer_call.finditer(code):
            name = match.group(1)
            if name == "ID_TIMER_TOAST" or (("ANIM" in name or "FADE" in name or "HOVER" in name) and
                                            name != "ID_TIMER_ANIMATION"):
                timer_offenders.append(f"{path.name}:{name}")
    if offenders:
        fail("feature code animates outside the central Animator: " + ", ".join(sorted(offenders)))
    if timer_offenders:
        fail("feature code creates its own animation timers: " + ", ".join(sorted(timer_offenders)))
    app = strip_cpp(read(root, "src/app/quicksift_application.cpp"))
    if "TickAnimations" not in app or "SetActivationHook" not in app or "UpdateAnimationCadence" not in app:
        fail("UpdateAnimations must drive the central Animator on the shared animation timer")


def verify_pane_scroll_paint_contracts(root: Path) -> None:
    """0.9.5.0 round 16: no paint at unscrolled layout rects; vacated rects repainted;
    overflow tooltip is a self-painted, mouse-transparent framework popup."""
    pane_raw = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    pane = strip_cpp(pane_raw)
    # Round 19: LayoutControls' section helpers sit directly above it, starting
    # at PlacePaneChild; the pre-scroll window covers them and LayoutControls.
    layout = pane[pane.find("void QuickSiftApplicationImpl::PlacePaneChild("):]
    layout_body = layout[:layout.find("closeFlyoutLayout();")]
    # A synchronous repaint inside layout paints a pane child at its natural
    # (unscrolled) rect before ApplyPaneScroll moves it with SWP_NOREDRAW.
    if "UpdateLanguageSelectorButton(" in layout_body or \
            re.search(r"\bSetWindowTextW\s*\(\s*(?!filmstripToggle_\b)", layout_body) or \
            re.search(r"\b(?:UpdateWindow|RDW_UPDATENOW)\b", layout_body):
        fail("LayoutControls must not repaint pane children at their unscrolled layout rects (no SetWindowTextW/UpdateWindow/RDW_UPDATENOW before ApplyPaneScroll)")
    after = layout[layout.find("closeFlyoutLayout();"):]
    if "ApplyPaneScroll(flyout)" not in after[:400]:
        fail("LayoutControls must apply the pane scroll right after the section layout")
    reposition = strip_cpp(function_body(pane_raw, "void QuickSiftApplicationImpl::RepositionPaneScroll("))
    if reposition.count("InvalidateUnderHiddenPaneChild(") < 2:
        fail("RepositionPaneScroll must invalidate the vacated rect on every move and hide")
    # 0.9.6.0: children are placed from the natural model whenever their live
    # position differs (the "offset != 0" shortcut left them clumped at the top),
    # in one DeferWindowPos batch; every offset write is clamped/saturated.
    for token in ("pane::NeedsReposition(", "pane::ScrolledTop(", "BeginDeferWindowPos(", "EndDeferWindowPos("):
        if token not in reposition:
            fail(f"RepositionPaneScroll must place children from the natural model: {token}")
    if re.search(r"offset\s*!=\s*0\s*\|\|\s*wasClipped", reposition):
        fail("RepositionPaneScroll must not skip moves at offset 0 (Settings clump regression)")
    # Smooth scroll: ScrollPaneBy goes through the eased/direct model, whose every
    # target/position write is the saturating clamp (core/smooth_scroll_policy.h).
    scroll_by = strip_cpp(function_body(pane_raw, "bool QuickSiftApplicationImpl::ScrollPaneBy("))
    for token in ("pane::SmoothScrollBy(", "pane::ScrollDirectBy("):
        if token not in scroll_by:
            fail(f"ScrollPaneBy must use the clamped smooth-scroll model: {token}")
    smooth_core = strip_cpp(read(root, "src/core/smooth_scroll_policy.h"))
    for name in ("inline bool SmoothScrollTo(", "inline bool ScrollDirectBy("):
        if not re.search(r"(?<![A-Za-z_])ScrollBy\(", function_body(smooth_core, name)):
            fail(f"smooth scroll {name} must use the saturating clamp helper ScrollBy")
    if "pane::TakeWheelPixels(" not in strip_cpp(function_body(pane_raw, "bool QuickSiftApplicationImpl::HandlePaneWheel(")):
        fail("HandlePaneWheel must accumulate high-resolution wheel deltas")
    if not (root / "scripts/checks/pane_scroll_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/pane_scroll_checks.cpp")
    hide = strip_cpp(function_body(pane_raw, "void QuickSiftApplicationImpl::HideLeftPaneSectionContentExcept("))
    if "InvalidateUnderHiddenPaneChild(" not in hide:
        fail("hiding a pane child must repaint what was under it")
    apply_scroll = strip_cpp(function_body(pane_raw, "void QuickSiftApplicationImpl::ApplyPaneScroll("))
    # 0.9.6.0 tab-switch cost: a natural rect placed with SWP_NOREDRAW in the same pass
    # never painted, so ApplyPaneScroll must not repaint under it (that repainted the
    # canvas + status bar on every switch to Settings); RepositionPaneScroll(true)
    # repaints only where the child was before the pass (panePaintedBeforeLayout_).
    if "InvalidateUnderHiddenPaneChild(" in apply_scroll or not re.search(r"RepositionPaneScroll\(\s*true\s*\)", apply_scroll):
        fail("ApplyPaneScroll must hand the just-placed children to RepositionPaneScroll(true) without repainting their never-painted natural rects")
    selector = strip_cpp(function_body(read(root, "src/ui/popup_menus_commands_and_folder_tree.cpp"),
        "void QuickSiftApplicationImpl::UpdateLanguageSelectorButton("))
    if "wcscmp" not in selector:
        fail("UpdateLanguageSelectorButton must only set the caption when it changes")
    gdi = read(root, "src/ui/framework/macos_ui_framework_gdi.cpp")
    create = strip_cpp(function_body(gdi, "HWND MacOsUiFramework::CreateOverflowTooltip("))
    if "TOOLTIPS_CLASS" in create or "WS_EX_TRANSPARENT" not in create:
        fail("the overflow tooltip must be the framework's own mouse-transparent popup")
    if "HTTRANSPARENT" not in strip_cpp(gdi):
        fail("the overflow tooltip window must be hit-test transparent")
    for event in ("hover-enter", "armed", "timer-fired", "shown", "hidden", "marked-truncated", "show-skipped"):
        if f'L"{event}"' not in gdi and f'L"{event}"' not in read(root, "src/ui/framework/macos_ui_framework.cpp"):
            fail(f"overflow tooltip trace event is missing: {event}")


SIDEBAR_PAINT_IO_TOKENS = ("CreateFileW", "CreateFile(", "_wfopen", "fopen(", "std::ifstream", "std::ofstream",
    "std::fstream", "fs::exists", "fs::status", "fs::file_size", "fs::directory_iterator",
    "fs::recursive_directory_iterator", "fs::last_write_time", "GetFileAttributes", "FindFirstFile",
    "ReadFile(", "sqlite3_", "persistentCache_", "PersistentCache")
SIDEBAR_PAINT_RESOURCE_TOKENS = ("CreateCompatibleBitmap", "CreateCompatibleDC", "CreateDIBSection", "CreateBitmap(")


def verify_sidebar_lag_contracts(root: Path) -> None:
    """0.9.6.0 sidebar lag fix: wheel scroll is frame-gated and repaints only the
    viewport + gutter and the shown children (no tabs, no z-order, no full-pane
    synchronous compose per wheel message); the backdrop base layer is cached; no
    per-paint GDI surface creation and no file / database I/O in sidebar paint paths."""
    pane = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    gdi = read(root, "src/ui/framework/macos_ui_framework_gdi.cpp")
    scroll = strip_cpp(function_body(pane, "bool QuickSiftApplicationImpl::ScrollPaneBy("))
    motion = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::BeginPaneScrollMotion("))
    if "BeginPaneScrollMotion(" not in scroll or "RequestPaneScrollFrame()" not in motion:
        fail("ScrollPaneBy must hand the move + compose to the frame gate (RequestPaneScrollFrame)")
    for signature in ("bool QuickSiftApplicationImpl::ScrollPaneBy(", "bool QuickSiftApplicationImpl::ScrollPaneTo(",
                      "void QuickSiftApplicationImpl::BeginPaneScrollMotion("):
        body = strip_cpp(function_body(pane, signature))
        for token in ("RedrawActiveFlyoutContents(", "UpdateWindow(", "RepositionPaneScroll(", "RedrawWindow("):
            if token in body:
                fail(f"{signature.split('::')[1]} must not repaint/move per wheel message: {token}")
    request = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::RequestPaneScrollFrame("))
    for token in ("pane::GateScrollApply(", "ArmPaneScrollFrame(", "kPaneScrollFrameMs", "ApplyPaneScrollFrame()"):
        if token not in request:
            fail(f"RequestPaneScrollFrame is missing: {token}")
    if "OnPaneScrollFrameTimer()" not in strip_cpp(read(root, "src/ui/navigation_input_and_session.cpp")):
        fail("OnTimer must flush the trailing pane scroll frame")
    if "KillTimer(hwnd_, ID_TIMER_PANE_SCROLL_FRAME)" not in read(root, "src/ui/main_window_chrome_and_messages.cpp"):
        fail("shutdown must kill ID_TIMER_PANE_SCROLL_FRAME")
    compose = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::ComposePaneAfterScroll("))
    if "pane::ScrollRepaintRect(" not in compose:
        fail("ComposePaneAfterScroll must invalidate only the viewport + scrollbar gutter")
    for token in ("flyoutTabs_", "SetWindowPos(", "RedrawActiveFlyoutContents(", "RaiseLeftPaneContentAboveBackdrop("):
        if token in compose:
            fail(f"a pane scroll must not repaint tabs or change z-order: {token}")
    reposition = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::RepositionPaneScroll("))
    if "pane::PaintConfinedToViewport(" not in reposition:
        fail("RepositionPaneScroll must not invalidate the main window under viewport-confined children")
    frame = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::LayoutLeftPaneAnimationFrame("))
    if not re.search(r"leftPaneContentVisible_\s*&&\s*restacked", frame):
        fail("the animation tick must re-raise content / repaint tabs only when the backdrop restacked")
    for signature in ("void QuickSiftApplicationImpl::DrawFlyoutBackdrop(",
                      "void QuickSiftApplicationImpl::PaintFlyoutBackdropBase("):
        body = strip_cpp(function_body(pane, signature))
        for token in SIDEBAR_PAINT_RESOURCE_TOKENS:
            if token in body:
                fail(f"no per-paint GDI surface creation in {signature.split('::')[1]}: {token}")
    backdrop = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::DrawFlyoutBackdrop("))
    for token in ("paneBackdropBase_.Begin(", "paneBackdropKey_", "GetClipBox("):
        if token not in backdrop:
            fail(f"DrawFlyoutBackdrop must reuse the cached base layer and blit the dirty clip box: {token}")
    buffered = strip_cpp(function_body(gdi, "void MacOsUiFramework::PaintBuffered("))
    if "paintSurface_.Begin(" not in buffered or \
            buffered.find("paintSurface_.Begin(") > buffered.find("CreateCompatibleDC("):
        fail("PaintBuffered must paint into the reused OffscreenSurface first (one-shot buffer only as fallback)")
    paint_paths = [(pane, "LRESULT QuickSiftApplicationImpl::OnDrawItem("),
                   (pane, "void QuickSiftApplicationImpl::DrawFlyoutBackdrop("),
                   (pane, "void QuickSiftApplicationImpl::PaintFlyoutBackdropBase("),
                   (pane, "void QuickSiftApplicationImpl::DrawFlyoutTab("),
                   (pane, "void QuickSiftApplicationImpl::PaintLibraryList("),
                   (pane, "void QuickSiftApplicationImpl::PaintLeftPaneFrostBehind("),
                   (gdi, "void MacOsUiFramework::PaintSidebarTab("),
                   (gdi, "void MacOsUiFramework::PaintPaneFrost("),
                   (gdi, "void MacOsUiFramework::PaintBuffered("),
                   (gdi, "void MacOsUiFramework::PaintItemBuffered(")]
    for text, signature in paint_paths:
        body = strip_cpp(function_body(text, signature))
        for token in SIDEBAR_PAINT_IO_TOKENS:
            if token in body:
                fail(f"no file or database I/O in the sidebar paint path {signature.split('::')[1]}: {token}")
    on_draw = strip_cpp(function_body(pane, "LRESULT QuickSiftApplicationImpl::OnDrawItem("))
    if "fs::path(" in on_draw or "libraryItemScratch_" not in on_draw:
        fail("the library item paint must reuse its item model and precomputed names (no per-item allocation)")
    frost = read(root, "src/ui/framework/ui_frost.cpp")
    if "std::lround" in strip_cpp(frost) or "ToChannelByte(" not in frost:
        fail("frost::Build must round through ToChannelByte (no libm call per channel)")
    if "OffscreenSurface" not in read(root, "src/ui/framework/ui_offscreen_surface.h") or \
            "src/ui/framework/ui_offscreen_surface.h" not in read(root, "CMakeLists.txt"):
        fail("ui_offscreen_surface.h must exist and be listed in CMakeLists.txt")
    if not (root / "scripts/checks/sidebar_paint_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/sidebar_paint_checks.cpp")


HOVER_PATHS = (
    ("src/ui/framework/macos_ui_framework.cpp", "LRESULT CALLBACK MacOsUiFramework::ButtonSubclassProc("),
    ("src/ui/framework/macos_ui_framework.cpp", "LRESULT CALLBACK MacOsUiFramework::OwnerDrawStaticSubclassProc("),
    ("src/ui/framework/macos_ui_framework.cpp", "void MacOsUiFramework::SetButtonHover("),
    ("src/ui/framework/macos_ui_framework.cpp", "animation::SurfaceMask MacOsUiFramework::TickAnimations("),
    ("src/ui/main_window_chrome_and_messages.cpp", "void QuickSiftApplicationImpl::UpdateTrafficHover("),
    ("src/ui/main_window_chrome_and_messages.cpp", "void QuickSiftApplicationImpl::InvalidateTrafficLights("),
    ("src/ui/main_window_chrome_and_messages.cpp", "LRESULT QuickSiftApplicationImpl::OnTitleMouseMove("),
    ("src/ui/main_window_chrome_and_messages.cpp", "LRESULT CALLBACK QuickSiftApplicationImpl::TitleOverlaySubclassProcImpl("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "LRESULT CALLBACK QuickSiftApplicationImpl::LibraryListSubclassProc("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::ComposePaneAfterScroll("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::OnPaneScrollFrameTimer("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::BeginPaneScrollMotion("),
)
ERASE_SUPPRESSED_PROCS = (
    ("src/ui/framework/macos_ui_framework.cpp", "LRESULT CALLBACK MacOsUiFramework::ButtonSubclassProc("),
    ("src/ui/framework/macos_ui_framework.cpp", "LRESULT CALLBACK MacOsUiFramework::OwnerDrawStaticSubclassProc("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "LRESULT CALLBACK QuickSiftApplicationImpl::LibraryListSubclassProc("),
    ("src/ui/main_window_chrome_and_messages.cpp", "LRESULT CALLBACK QuickSiftApplicationImpl::TitleOverlaySubclassProcImpl("),
)


def verify_hover_and_smooth_scroll_contracts(root: Path) -> None:
    """0.9.6.0 hover flicker + smooth pane scroll: hover and scroll paths never erase
    (no RDW_ERASE / InvalidateRect(..., TRUE)), owner-draw controls suppress
    WM_ERASEBKGND, a button repaints only on a real hover change, every
    parent-surface button/checkbox paint is composed off-screen and presented in one
    BitBlt, and the pane scroll eases on the shared 16 ms frame timer, which stops
    once settled (instant with reduced motion, 1:1 for precision touchpads)."""
    for path, signature in HOVER_PATHS:
        body = strip_cpp(function_body(read(root, path), signature))
        name = signature.split("::")[1]
        if re.search(r"RDW_ERASE\b", body):
            fail(f"hover/scroll path must not erase (RDW_ERASE): {name}")
        if re.search(r"InvalidateRect\s*\([^;]*\bTRUE\s*\)", body):
            fail(f"hover/scroll path must not erase (InvalidateRect(..., TRUE)): {name}")
    for path, signature in ERASE_SUPPRESSED_PROCS:
        body = strip_cpp(function_body(read(root, path), signature))
        if not re.search(r"case\s+WM_ERASEBKGND\s*:\s*return\s+1\s*;", body):
            fail(f"owner-drawn control must handle WM_ERASEBKGND (return 1): {signature.split('::')[1]}")
    framework = read(root, "src/ui/framework/macos_ui_framework.cpp")
    button_proc = strip_cpp(function_body(framework, "LRESULT CALLBACK MacOsUiFramework::ButtonSubclassProc("))
    if button_proc.count("hover::Transition(") < 2:
        fail("ButtonSubclassProc must repaint only on a real hover change (core::hover::Transition on enter and leave)")
    gdi = read(root, "src/ui/framework/macos_ui_framework_gdi.cpp")
    for signature, layers in (("bool MacOsUiFramework::PaintButton(", "PaintButtonLayers("),
                              ("void MacOsUiFramework::PaintCheckbox(", "PaintCheckboxLayers(")):
        body = strip_cpp(function_body(gdi, signature))
        first = body.find("PaintBuffered(")
        if "paintSurface_.InUse()" not in body or first < 0 or first > body.find(layers):
            fail(f"{signature.split('::')[1]} must compose off-screen (PaintBuffered) before drawing layers to the screen DC")
        if "Gdiplus::" in body or "CreateSolidBrush(" in body:
            fail(f"{signature.split('::')[1]} must only choose the target; the layers live in {layers}")
    chrome = read(root, "src/ui/main_window_chrome_and_messages.cpp")
    traffic = strip_cpp(function_body(chrome, "void QuickSiftApplicationImpl::UpdateTrafficHover("))
    if "InvalidateTrafficLights()" not in traffic or "InvalidateTitleBar()" in traffic:
        fail("a traffic-light hover change must repaint only the lights (InvalidateTrafficLights)")
    pane = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    clean_pane = strip_cpp(pane)
    if "ScrollWindowEx(" in clean_pane:
        fail("the pane must not scroll with ScrollWindowEx (children carry position-dependent frost slices)")
    timer = strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::OnPaneScrollFrameTimer("))
    for token in ("StepPaneSmoothScroll(", "DisarmPaneScrollFrame()", "ArmPaneScrollFrame(kPaneScrollFrameMs)",
                  "ApplyPaneScrollFrame()", "StopPaneSmoothScroll()"):
        if token not in timer:
            fail(f"OnPaneScrollFrameTimer must step the ease on the frame timer and stop it once settled: {token}")
    step = strip_cpp(function_body(pane, "int QuickSiftApplicationImpl::StepPaneSmoothScroll("))
    for token in ("pane::StepSmoothScroll(", "kPaneSmoothScrollTimeConstantMs", "kPaneSmoothScrollSettlePx",
                  "kPaneSmoothScrollMaxStepMs"):
        if token not in step:
            fail(f"StepPaneSmoothScroll must use the core model and named constants: {token}")
    if "CurrentVisualEffects().Animate()" not in strip_cpp(
            function_body(pane, "bool QuickSiftApplicationImpl::PaneSmoothScrollEnabled(")):
        fail("smooth pane scroll must honour reduced motion (CurrentVisualEffects().Animate())")
    wheel = strip_cpp(function_body(pane, "bool QuickSiftApplicationImpl::HandlePaneWheel("))
    for token in ("pane::IsPreciseWheel(", "PaneScrollMotion::Direct", "pane::TakeWheelPixels("):
        if token not in wheel:
            fail(f"HandlePaneWheel must pass precision-touchpad deltas through 1:1: {token}")
    if "StopPaneSmoothScroll()" not in strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::SetActiveFlyout(")):
        fail("a tab switch / pane close must stop the running ease (StopPaneSmoothScroll)")
    if "pane::ClampSmooth(" not in strip_cpp(function_body(pane, "void QuickSiftApplicationImpl::RepositionPaneScroll(")):
        fail("RepositionPaneScroll must keep a running ease inside the clamps (ClampSmooth)")
    metrics = read(root, "src/ui/ui_layout_metrics.h")
    for token in ("kPaneSmoothScrollTimeConstantMs", "kPaneSmoothScrollSettlePx", "kPaneSmoothScrollMaxStepMs",
                  "kPaneSmoothScrollPrecisionHoldMs", "kTrafficLightRepaintMarginDip"):
        if not re.search(rf"inline constexpr[^;\n]*\b{token}\b", metrics):
            fail(f"named smooth-scroll / hover constant missing from ui_layout_metrics.h: {token}")
    core = strip_cpp(read(root, "src/core/smooth_scroll_policy.h"))
    if re.search(r"#\s*include\s*<windows\.h>|\bHWND\b|std::vector|std::function|\bnew\b", core):
        fail("core/smooth_scroll_policy.h must stay portable and allocation-free")
    if "src/core/smooth_scroll_policy.h" not in read(root, "CMakeLists.txt"):
        fail("CMake does not list src/core/smooth_scroll_policy.h")
    if not (root / "scripts/checks/smooth_scroll_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/smooth_scroll_checks.cpp")


def verify_left_pane_motion_contracts(root: Path) -> None:
    """0.9.6.0 pane spring-out artifact, slow switch to Settings and Settings scroll lag:
    children show only while the moving backdrop covers them, backdrop moves repaint what
    they uncover, tab hover has intent, a switch repaints only what changed (no canvas
    repaint, cached regions, two tabs), scroll frames come from a high-resolution pacer
    (WM_TIMER at 16 ms fired at ~32 Hz), and switch/scroll timing is logged rate-limited.
    Mirrored in verify-source.ps1."""
    pane = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    def body(signature: str) -> str:
        return strip_cpp(function_body(pane, signature))
    core = read(root, "src/core/left_pane_motion_policy.h")
    for token in ("constexpr bool ContentFitsPane(", "constexpr Exposure ExposedByMove(", "constexpr TabHoverDecision DecideTabHover(",
                  "constexpr bool TabNeedsRepaint(", "struct RegionShape", "struct FrameStats", "constexpr bool StatsDue(",
                  "constexpr int FramePeriodUs(", "class FrameGate", "constexpr double TickQuantizedIntervalMs("):
        if token not in core:
            fail(f"core/left_pane_motion_policy.h is missing: {token}")
    if re.search(r"#\s*include\s*<windows\.h>|\bHWND\b|std::vector|std::function|\bnew\b", strip_cpp(core)):
        fail("core/left_pane_motion_policy.h must stay portable and allocation-free")
    cmake = read(root, "CMakeLists.txt")
    for header in ("src/core/left_pane_motion_policy.h", "src/ui/framework/frame_pacer.h"):
        if header not in cmake:
            fail(f"CMake does not list {header}")
    checks = root / "scripts/checks/left_pane_motion_checks.cpp"
    if not checks.exists():
        fail("portable check program is missing: scripts/checks/left_pane_motion_checks.cpp")
    for token in ("ContentFitsPane(", "ExposedByMove(", "DecideTabHover(", "TickQuantizedIntervalMs(", "FrameGate"):
        if token not in checks.read_text(encoding="utf-8"):
            fail(f"left_pane_motion_checks.cpp must exercise {token}")
    metrics = read(root, "src/ui/ui_layout_metrics.h")
    for token in ("kLeftPaneEdgeRepaintMarginDip", "kLeftPaneTabHoverStillDip", "kLeftPaneTabHoverDwellMs", "kAutoHidePollMs",
                  "kLeftPaneOpenHoverPollMs", "kPaneFrameMinHz", "kPaneFrameMaxHz", "kPaneScrollTimerRequestMs",
                  "kPaneScrollStatsLogIntervalMs", "kPaneTabSwitchLogIntervalMs"):
        if not re.search(rf"inline constexpr[^;\n]*\b{token}\b", metrics):
            fail(f"named left-pane motion constant missing from ui_layout_metrics.h: {token}")
    if re.search(r"\bkLeftPaneContentRevealBlend\b|\bkLeftPaneContentHideBlend\b", strip_cpp(metrics) + strip_cpp(pane)):
        fail("pane content reveal must be geometric (ContentFitsPane), not the old blend thresholds")
    if not re.search(r"inline constexpr[^;\n]*\bkAnimationTimerRequestMs\b", read(root, "src/ui/ui_design_tokens.h")):
        fail("ui_design_tokens.h must define kAnimationTimerRequestMs")
    cadence = strip_cpp(function_body(read(root, "src/app/quicksift_application.cpp"),
        "void QuickSiftApplicationImpl::UpdateAnimationCadence("))
    if "tokens::kAnimationTimerRequestMs" not in cadence or "kAnimationFrameMs" in cadence:
        fail("UpdateAnimationCadence must request kAnimationTimerRequestMs (a 16 ms request fires at ~32 Hz)")
    # 1. Spring-out artifact.
    if "pane_motion::ContentFitsPane(" not in body("bool QuickSiftApplicationImpl::LeftPaneShouldShowContent("):
        fail("LeftPaneShouldShowContent must show children only while the backdrop covers them (ContentFitsPane)")
    place = body("bool QuickSiftApplicationImpl::PlaceLeftPaneBackdrop(")
    if place.count("InvalidateLeftPaneExposure(") < 2 or "leftPaneBackdropLastRect_" not in place:
        fail("PlaceLeftPaneBackdrop must repaint what both a move and a hide uncover (InvalidateLeftPaneExposure)")
    exposure = body("void QuickSiftApplicationImpl::InvalidateLeftPaneExposure(")
    if "pane_motion::ExposedByMove(" not in exposure or "kLeftPaneEdgeRepaintMarginDip" not in exposure:
        fail("InvalidateLeftPaneExposure must use core ExposedByMove with the named edge margin")
    below = body("void QuickSiftApplicationImpl::InvalidateBelowLeftPaneBackdrop(")
    if "RDW_ALLCHILDREN | RDW_ERASE" in below or re.search(r"RedrawWindow\(hwnd_[^;]*RDW_ALLCHILDREN", below) or \
            "child == canvas_" not in below or "leftPaneCanvasExposed_ = true" not in below:
        fail("backdrop exposure must repaint the parent and GDI siblings only, never a D2D canvas frame per tick")
    frame = body("void QuickSiftApplicationImpl::LayoutLeftPaneAnimationFrame(")
    for token in ("UpdateWindow(flyoutBackdrop_)", "leftPaneCanvasExposed_", "InvalidateCanvas()"):
        if token not in frame:
            fail(f"LayoutLeftPaneAnimationFrame must compose each frame and settle the canvas once: {token}")
    # 2. Slow switch to Settings.
    hover = body("void QuickSiftApplicationImpl::UpdateAutoHideFromCursor(")
    for token in ("pane_motion::DecideTabHover(", "kLeftPaneTabHoverStillDip", "kLeftPaneTabHoverDwellMs", "TabHoverDecision::Switch"):
        if token not in hover:
            fail(f"tab hover must use hover intent: {token}")
    switch = body("void QuickSiftApplicationImpl::SetActiveFlyout(")
    for token in ("kLeftPaneOpenHoverPollMs", "kAutoHidePollMs", "LogPaneTabSwitch(", "paneWork_.Reset()"):
        if token not in switch:
            fail(f"SetActiveFlyout is missing: {token}")
    if "kAutoHidePollMs" not in pane[pane.find("StartUiTimer(ID_TIMER_AUTOHIDE"):][:80]:
        fail("the auto-hide poll must start at kAutoHidePollMs")
    log_switch = body("void QuickSiftApplicationImpl::LogPaneTabSwitch(")
    if "kPaneTabSwitchLogIntervalMs" not in log_switch or "paneWork_." not in log_switch:
        fail("pane_tab_switch must be rate-limited and carry the work counts")
    if "L\"pane_tab_switch\"" not in pane:
        fail("the pane_tab_switch log key is missing")
    reposition = body("void QuickSiftApplicationImpl::RepositionPaneScroll(")
    if "panePaintedBeforeLayout_" not in reposition or reposition.count("ForgetPaneRegion(") < 3:
        fail("RepositionPaneScroll must repaint only pre-layout pixels and forget regions it replaces")
    if "DisarmPaneScrollFrame()" not in reposition or "KillTimer(" in reposition:
        fail("RepositionPaneScroll must stop the frame source through DisarmPaneScrollFrame")
    layout_controls = body("void QuickSiftApplicationImpl::LayoutControls(")
    capture = layout_controls.find("CapturePanePaintedRects()")
    if capture < 0 or capture > layout_controls.find("HideLeftPaneSectionContentExcept("):
        fail("LayoutControls must capture the pre-layout painted rects before hiding/placing pane children")
    for signature in ("void QuickSiftApplicationImpl::LayoutFoldersSection(", "void QuickSiftApplicationImpl::LayoutInfoSection(",
                      "void QuickSiftApplicationImpl::LayoutButtonFlowSection(", "void QuickSiftApplicationImpl::LayoutSettingsSection(",
                      "void QuickSiftApplicationImpl::PlacePaneChild("):
        section = body(signature)
        for token in ("SetWindowTextW(", "UpdateWindow(", "RDW_UPDATENOW", "UpdateLanguageSelectorButton("):
            if token in section:
                fail(f"{signature.split('::')[1]} must not paint a child at its natural rect ({token}): nothing may paint before ApplyPaneScroll")
    place_child = body("void QuickSiftApplicationImpl::PlacePaneChild(")
    if "PaneRegionCached(" not in place_child or "RememberPaneRegion(" not in place_child:
        fail("PlacePaneChild must skip SetWindowRgn for an unchanged shape (region cache)")
    compose = body("void QuickSiftApplicationImpl::RedrawActiveFlyoutContents(")
    if "pane_motion::TabNeedsRepaint(" not in compose:
        fail("a section switch must repaint only the tabs whose look changed (TabNeedsRepaint)")
    hide = body("void QuickSiftApplicationImpl::HideLeftPaneSectionContentExcept(")
    if "PanePaintedRect(" not in hide:
        fail("hiding a pane child must repaint only what it could have painted (PanePaintedRect)")
    # 3. Settings scroll lag.
    arm = body("void QuickSiftApplicationImpl::ArmPaneScrollFrame(")
    for token in ("paneFramePacer_.Start(", "WM_APP_PANE_FRAME", "pane_motion::FramePeriodUs(", "kPaneFrameMinHz",
                  "kPaneScrollTimerRequestMs", "ID_TIMER_PANE_SCROLL_FRAME"):
        if token not in arm:
            fail(f"ArmPaneScrollFrame is missing: {token}")
    disarm = body("void QuickSiftApplicationImpl::DisarmPaneScrollFrame(")
    if "paneFramePacer_.Stop()" not in disarm or "KillTimer(hwnd_, ID_TIMER_PANE_SCROLL_FRAME)" not in disarm:
        fail("DisarmPaneScrollFrame must stop both frame sources")
    message = body("void QuickSiftApplicationImpl::OnPaneFrameMessage(")
    consumed = message.find("paneFramePacer_.Consumed()")
    if consumed < 0 or consumed > message.find("OnPaneScrollFrameTimer()"):
        fail("OnPaneFrameMessage must release the one-in-flight gate before running the frame")
    for signature in ("void QuickSiftApplicationImpl::BeginPaneScrollMotion(", "void QuickSiftApplicationImpl::RequestPaneScrollFrame(",
                      "void QuickSiftApplicationImpl::OnPaneScrollFrameTimer("):
        if "SetTimer(" in body(signature):
            fail(f"{signature.split('::')[1]} must arm frames through ArmPaneScrollFrame, not SetTimer")
    chrome = strip_cpp(read(root, "src/ui/main_window_chrome_and_messages.cpp"))
    if "case WM_APP_PANE_FRAME:" not in chrome or "paneFramePacer_.Shutdown()" not in chrome:
        fail("the main window must dispatch WM_APP_PANE_FRAME and shut the pacer down")
    teardown = strip_cpp(function_body(read(root, "src/app/quicksift_application.cpp"),
        "void QuickSiftApplicationImpl::StopAllWorkersForTeardown("))
    if "paneFramePacer_.Shutdown()" not in teardown:
        fail("StopAllWorkersForTeardown must join the pane frame pacer")
    pacer = strip_cpp(read(root, "src/ui/framework/frame_pacer.h"))
    for token in ("CREATE_WAITABLE_TIMER_HIGH_RESOLUTION", "gate_.TryPost()", "WaitForMultipleObjects(", "thread_.join()"):
        if token not in pacer:
            fail(f"frame_pacer.h is missing: {token}")
    if re.search(r"\bSleep\s*\(|\bYieldProcessor\b|while\s*\(\s*true\s*\)|DwmFlush\s*\(", pacer):
        fail("the frame pacer must block on its timer (no sleep/spin/DwmFlush loop)")
    record = body("void QuickSiftApplicationImpl::RecordPaneScrollFrame(")
    if re.search(r"QS_LOG|std::wstring|std::to_wstring|emplace_back|push_back", record):
        fail("RecordPaneScrollFrame runs every frame: no logging or allocation")
    stats = body("void QuickSiftApplicationImpl::MaybeLogPaneScrollStats(")
    if "pane_motion::StatsDue(" not in stats or "kPaneScrollStatsLogIntervalMs" not in stats:
        fail("pane_scroll_stats must be rate-limited through StatsDue")
    if "L\"pane_scroll_stats\"" not in pane:
        fail("the pane_scroll_stats log key is missing")
    if "RecordPaneScrollFrame(" not in body("void QuickSiftApplicationImpl::ApplyPaneScrollFrame("):
        fail("every applied scroll frame must be recorded for pane_scroll_stats")


def verify_first_pane_paint_contracts(root: Path) -> None:
    """0.9.5.0 round 18: the first pane paint froze for seconds because the sidebar
    tab label was GDI+ text; Gdiplus::Font from a family name loads GDI+'s whole
    installed-font collection on first use. No GDI+ text anywhere; [Pane] timing stays."""
    for path in sorted((root / "src").rglob("*.cpp")) + sorted((root / "src").rglob("*.h")):
        text = strip_cpp(path.read_text(encoding="utf-8-sig", errors="replace"))
        if re.search(r"\bGdiplus::(?:Font|FontFamily|InstalledFontCollection|PrivateFontCollection)\b", text) or \
                re.search(r"\.\s*(?:DrawString|MeasureString)\s*\(", text):
            fail(f"GDI+ text is not allowed (first use loads every installed font on the UI thread): {path.relative_to(root)}")
    gdi = strip_cpp(function_body(read(root, "src/ui/framework/macos_ui_framework_gdi.cpp"),
        "void MacOsUiFramework::PaintSidebarTab("))
    if "SidebarTabFont(" not in gdi or "DrawTextW(" not in gdi:
        fail("PaintSidebarTab must draw its label with GDI and the cached SidebarTabFont")
    pane = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    for event in ("pane_open", "pane_reveal", "pane_first_paint", "pane_frost_capture", "pane_slow_paint"):
        if f'L"{event}"' not in pane:
            fail(f"[Pane] timing event is missing: {event}")
    if "core/pane_timing.h" not in app_internal_text(root):
        fail("the [Pane] timing recorder (core/pane_timing.h) must stay wired in")


def verify_worker_lifetime_contracts(root: Path) -> None:
    """0.9.5.0 round 19: app-owned worker threads (ratings, batch, search, deferred
    startup) carry a shutdown token, wake the UI only through PostFromWorker, and are
    all joined by StopAllWorkersForTeardown before the persistent cache closes."""
    for folder in ("src/app", "src/ui"):
        for path in sorted((root / folder).rglob("*.cpp")):
            text = strip_cpp(path.read_text(encoding="utf-8-sig", errors="replace"))
            for match in re.finditer(r"std::thread\s*\(\s*\[([^\]]*)\]", text):
                captures = match.group(1)
                if re.search(r"(?<![\w.])this\b", captures) and "token = workerLifetime_.Issue()" not in captures:
                    fail(f"worker thread captures this without a shutdown token: {path.relative_to(root)}")
            if re.search(r"PostMessageW\s*\([^;]*WM_APP_(?:RATINGS_WORKER_DONE|BATCH_WORKER_DONE|SEARCH_WORKER|STARTUP_READY)\b", text):
                fail(f"worker completion must be posted through PostFromWorker: {path.relative_to(root)}")
    app = strip_cpp(read(root, "src/app/quicksift_application.cpp"))
    stop = function_body(app, "void QuickSiftApplicationImpl::StopAllWorkersForTeardown(")
    for token in ("workerLifetime_.Revoke()", "deferredStartupThread_.join()", "StopRatingsWorker()",
                  "StopBatchWorker()", "StopSearchWorker()"):
        if token not in stop:
            fail(f"StopAllWorkersForTeardown is missing: {token}")
    if stop.find("workerLifetime_.Revoke()") > stop.find("deferredStartupThread_.join()"):
        fail("StopAllWorkersForTeardown must revoke the worker token before joining")
    if "StopAllWorkersForTeardown()" not in function_body(app, "QuickSiftApplicationImpl::~QuickSiftApplicationImpl("):
        fail("the application destructor must stop all workers")
    post = function_body(app, "bool QuickSiftApplicationImpl::PostFromWorker(")
    if "RunIfAlive" not in post:
        fail("PostFromWorker must post only while the worker token is alive")
    chrome = strip_cpp(read(root, "src/ui/main_window_chrome_and_messages.cpp"))
    # Round 19: WM_DESTROY delegates to OnMainWindowDestroyed, which joins every app
    # worker before StopServicesForShutdown closes the persistent cache.
    destroy_case = chrome[chrome.find("case WM_DESTROY: {"):]
    destroyed = function_body(chrome, "void QuickSiftApplicationImpl::OnMainWindowDestroyed(")
    services = function_body(chrome, "void QuickSiftApplicationImpl::StopServicesForShutdown(")
    stop_at = destroyed.find("StopAllWorkersForTeardown()")
    services_at = destroyed.find("StopServicesForShutdown()")
    if "case WM_DESTROY: {" not in chrome or "OnMainWindowDestroyed()" not in destroy_case[:120] or \
            stop_at < 0 or services_at < 0 or stop_at > services_at or \
            "persistentCache_.CloseForShutdown()" not in services or \
            "persistentCache_.CloseForShutdown()" in destroyed:
        fail("WM_DESTROY (normal close and Force quit) must stop all workers before the cache closes")
    search = strip_cpp(read(root, "src/ui/thumbnail_search_controller.cpp"))
    if re.search(r"\bhwnd_\b", function_body(search, "void QuickSiftApplicationImpl::SearchWorkerLoop(")):
        fail("SearchWorkerLoop runs on the worker thread and must not read hwnd_")
    deferred = function_body(app, "void QuickSiftApplicationImpl::StartDeferredStartup(")
    lambda_body = deferred[deferred.find("std::thread"):]
    if re.search(r"\bhwnd_\b", lambda_body[lambda_body.find("]"):]):
        fail("the deferred startup worker must not read hwnd_")
    if not (root / "scripts" / "checks" / "lifecycle_checks.cpp").exists():
        fail("portable check program is missing: scripts/checks/lifecycle_checks.cpp")


def verify_diagnostic_retention_contracts(root: Path) -> None:
    """0.9.5.0 round 19: diagnostic files older than 7 days are deleted on a
    background-priority thread; only QuickSift's own names in its own two folders,
    never the current session log, never a reparse point, never recursive, logged."""
    policy = read(root, "src/core/log_retention.h")
    for token in ("kMaxAge{ 24 * 7 }", "Skip::CurrentSession", "Skip::ReparsePoint", "Skip::NotOurs",
                  "Skip::WrongFolder"):
        if token not in policy:
            fail(f"diagnostic retention policy is missing: {token}")
    log = strip_cpp(read(root, "src/diagnostics/diagnostic_log.cpp"))
    cleanup = function_body(read(root, "src/diagnostics/diagnostic_log.cpp"), "CleanupSummary CleanupOldDiagnosticFiles(")
    for token in ("lr::Plan(", "SessionLogPath()", "DeleteOwnDiagnosticFile(", "L\"old_file_deleted\"",
                  "L\"cleanup_complete\"", "cancelled()"):
        if token not in cleanup:
            fail(f"diagnostic cleanup is missing: {token}")
    if "DeleteFileW" in cleanup or "fs::remove" in cleanup:
        fail("diagnostic cleanup must delete only through DeleteOwnDiagnosticFile (handle re-check, no link following)")
    deleter = function_body(log, "DeleteOutcome DeleteOwnDiagnosticFile(")
    for token in ("FILE_FLAG_OPEN_REPARSE_POINT", "FILE_ATTRIBUTE_REPARSE_POINT", "kMaxAge", "FileDispositionInfo"):
        if token not in deleter:
            fail(f"DeleteOwnDiagnosticFile is missing: {token}")
    lister = function_body(log, "bool ListRetentionCandidates(")
    if "FILE_ATTRIBUTE_REPARSE_POINT" not in lister:
        fail("diagnostic cleanup must skip a Logs/CrashReports folder that is a reparse point")
    for forbidden in ("recursive_directory_iterator", "remove_all", "SHFileOperation"):
        if forbidden in log:
            fail(f"diagnostic cleanup must never recurse or bulk-delete: {forbidden}")
    app = strip_cpp(read(root, "src/app/quicksift_application.cpp"))
    start = function_body(app, "void QuickSiftApplicationImpl::StartDiagnosticsCleanup(")
    for token in ("THREAD_MODE_BACKGROUND_BEGIN", "CleanupOldDiagnosticFiles", "token.StopRequested()"):
        if token not in start:
            fail(f"diagnostic cleanup must run on a cancellable background-priority thread: {token}")
    if "StartDiagnosticsCleanup()" not in function_body(app, "void QuickSiftApplicationImpl::StartDeferredStartup("):
        fail("diagnostic cleanup must start after the first frame (StartDeferredStartup)")
    if "diagnosticsCleanupThread_.join()" not in function_body(app, "void QuickSiftApplicationImpl::StopAllWorkersForTeardown("):
        fail("teardown must join the diagnostic cleanup thread")
    help_text = read(root, "src/localization.cpp")
    if "older than 7 days" not in help_text or "cũ hơn 7 ngày" not in help_text:
        fail("Help (EN and VI) must describe the 7-day diagnostic cleanup")
    if "older than 7 days" not in read(root, "USER_GUIDE.md"):
        fail("USER_GUIDE.md must describe the 7-day diagnostic cleanup")


def verify_dead_image_source_cache_removed(root: Path) -> None:
    """0.9.5.0 round 19: the Direct2D image-source cache (wicImageSources_) was never
    drawn from (the UI thread never decodes); it stays gone. The Shell fallback owns
    its WIC factory creation."""
    for path in sorted((root / "src").rglob("*.cpp")) + sorted((root / "src").rglob("*.h")):
        text = strip_cpp(path.read_text(encoding="utf-8-sig", errors="replace"))
        for token in ("wicImageSources_", "WicImageSourceEntry", "GetOrCreateWicImageSource",
                      "DrawWicImageSourceFit", "ClearWicImageSources", "CreateImageSourceFromWic",
                      "ID2D1ImageSourceFromWic"):
            if re.search(rf"\b{token}\b", text):
                fail(f"the removed Direct2D image-source cache is back ({token}): {path.relative_to(root)}")
    fallback = strip_cpp(function_body(read(root, "src/ui/graphics_resources_and_image_cache.cpp"),
        "ComPtr<ID2D1Bitmap> QuickSiftApplicationImpl::GetOrCreateShellFallback("))
    for forbidden in ("GetImage(", "CoCreateInstance(", "SHCreateItemFromParsingName("):
        if forbidden in fallback:
            fail("Shell fallback paint must stay asynchronous: " + forbidden)
    if "shellPreviewService_.Request(" not in fallback:
        fail("Shell fallback must use the isolated service")
    child = read(root, "src/work/shell_preview_service.cpp")
    if child.find("CoCreateInstance(CLSID_WICImagingFactory") > child.find("shell->GetImage("):
        fail("Shell child must create WIC before expensive handler extraction")
    contracts = {
        "src/ui/graphics_resources_and_image_cache.cpp": ("CacheKeyView", "std::array<int, 2>", "bitmapEvictionScratch_", "ClearScratch"),
        "src/ui/canvas_rendering_and_overlays.cpp": ("compareLayoutKey_.Matches", "canvasGradientBrushes_", "DrainShellFallbackResults"),
        "src/ui/navigation_input_and_session.cpp": ("sessionWriter_.Submit", "sessionWriter_.Drain"),
        "src/ui/main_window_chrome_and_messages.cpp": ("SaveSession(true)", "shellPreviewService_.Stop()"),
        "src/bundled_codecs.cpp": ("FindLargestEmbeddedJpeg(bytes, options.isCancelled)",),
        "src/persistent_cache.cpp": ("derivativeSpace_.NeedsRefresh", "derivativeSpace_.Reserve", "FlushNativeOutputFile(file)", "ReplaceFileAtomically(temporary, destination)"),
    }
    for path, tokens in contracts.items():
        for token in tokens:
            if token not in read(root, path): fail("Optimization safety contract missing: " + token)
    if not (root / "scripts/checks/optimization_checks.cpp").exists():
        fail("Optimization regression checks are missing")



def verify_title_layout_contracts(root: Path) -> None:
    """0.9.5.0 round 19: LayoutControls re-lays the title bar only when one of its
    inputs changed (TitleLayoutKey) or it was marked dirty (DPI, fonts, language, theme)."""
    header = read(root, "src/app/quicksift_application_internal.h")
    key = header[header.find("struct TitleLayoutKey {"):]
    key = key[:key.find("\n    };")]
    for token in ("int width", "UINT dpi", "bool fullscreen", "bool fullscreenTitleVisible", "bool singleOrCompare",
                  "AppTheme theme", "widths", "operator=="):
        if token not in key:
            fail(f"TitleLayoutKey is missing an input: {token}")
    layout = read(root, "src/ui/main_window_controls_layout_and_painting.cpp")
    title = strip_cpp(function_body(layout, "void QuickSiftApplicationImpl::LayoutTitleControls("))
    for token in ("CurrentTitleLayoutKey(width)", "titleLayoutApplied_ == key", "titleLayoutDirty_", "key.fullscreen",
                  "key.widths"):
        if token not in title:
            fail(f"LayoutTitleControls skip guard is missing: {token}")
    if "MeasuredTitleButtonWidthsPx()" in title:
        fail("LayoutTitleControls must use the widths measured into its TitleLayoutKey")
    if "MeasuredTitleButtonWidthsPx()" not in function_body(layout, "QuickSiftApplicationImpl::CurrentTitleLayoutKey("):
        fail("TitleLayoutKey must include the measured caption widths")
    controls = strip_cpp(function_body(layout, "void QuickSiftApplicationImpl::LayoutControls("))
    if not re.search(r"LayoutTitleControls\(width,\s*false\)", controls):
        fail("LayoutControls must call the guarded LayoutTitleControls(width, false)")
    for relative, signature in (("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::OnDpiChanged("),
                                ("src/ui/app_theme_documents_and_localization.cpp", "void QuickSiftApplicationImpl::RefreshLocalizedText("),
                                ("src/ui/app_theme_documents_and_localization.cpp", "void QuickSiftApplicationImpl::ApplyTheme("),
                                ("src/ui/main_window_chrome_and_messages.cpp", "void QuickSiftApplicationImpl::RecreateUiFonts(")):
        if "MarkTitleLayoutDirty()" not in function_body(read(root, relative), signature):
            fail(f"{signature.split('::')[-1]} must mark the title layout dirty")


APP_STATE_STRUCTS = ("ChromeState", "PaneState", "ViewerState", "BrowseState", "MetadataState",
                     "RatingsExchangeState", "BatchState", "SearchState", "HudState", "SessionLogBrowserState")


LOG_AND_CONTINUE_EXEMPT = ("src/diagnostics/diagnostic_log.cpp", "src/main.cpp")
LOG_AND_CONTINUE_EXEMPT_DIRS = ("src/ui/framework/", "src/platform/")


def verify_log_and_continue_contracts(root: Path) -> None:
    """0.9.5.0 round 19: catch (...) boundaries in the Windows app layer log through
    QS_LOG_AND_CONTINUE (noexcept, per-site rate limit) or say why they are silent
    with QS_CATCH_SILENT_BY_DESIGN. The logger itself, the crash path, the portable
    core library (no diagnostics dependency) and the UI framework (errorSink) are
    exempt."""
    core_header = strip_cpp(read(root, "src/core/log_and_continue.h"))
    for token in ("bool Report(LogRateLimiter& limiter", ") noexcept {", "DescribeCurrentException() noexcept",
                  "#define QS_CATCH_SILENT_BY_DESIGN(reason)"):
        if token not in core_header:
            fail(f"log-and-continue core contract is missing: {token}")
    glue = strip_cpp(read(root, "src/diagnostics/log_and_continue.h"))
    for token in ("inline void LogAndContinue(core::LogRateLimiter& limiter", "std::wstring_view site) noexcept {",
                  "#define QS_LOG_AND_CONTINUE(category, site)", "static ::quicksift::core::LogRateLimiter",
                  "kBurstPerSite"):
        if token not in glue:
            fail(f"QS_LOG_AND_CONTINUE contract is missing: {token}")
    cmake = read(root, "CMakeLists.txt")
    for header in ("src/core/log_and_continue.h", "src/diagnostics/log_and_continue.h"):
        if header not in cmake:
            fail(f"log-and-continue header is not registered in CMake: {header}")
    core_block = re.search(r"add_library\(QuickSiftCore STATIC(.*?)\)", cmake, re.S)
    core_files = set(core_block.group(1).split()) if core_block else set()
    empty_catch = re.compile(r"catch\s*\(\s*\.\.\.\s*\)\s*\{\s*\}")
    for path in sorted((root / "src").rglob("*.cpp")):
        relative = path.relative_to(root).as_posix()
        if relative in core_files or relative in LOG_AND_CONTINUE_EXEMPT or relative.startswith("src/core/") \
                or any(relative.startswith(d) for d in LOG_AND_CONTINUE_EXEMPT_DIRS):
            continue
        if relative not in cmake:
            continue
        raw = path.read_text(encoding="utf-8-sig")
        # Comments only (the pattern cannot appear inside the string literals used here).
        text = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), raw, flags=re.S))
        found = empty_catch.search(text)
        if found:
            line = text[:found.start()].count("\n") + 1
            fail(f"empty catch (...) in {relative}:{line}; use QS_LOG_AND_CONTINUE or QS_CATCH_SILENT_BY_DESIGN")
        if "QS_LOG_AND_CONTINUE(" in text and '#include "diagnostics/log_and_continue.h"' not in raw:
            fail(f"{relative} uses QS_LOG_AND_CONTINUE without including diagnostics/log_and_continue.h")
    checks = read(root, "scripts/checks/lifecycle_checks.cpp")
    if "LogAndContinueChecks();" not in checks or '#include "core/log_and_continue.h"' not in checks:
        fail("lifecycle_checks must exercise the log-and-continue helper")


LAYOUT_CONSTANT_FUNCTIONS = (
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::LayoutFoldersSection("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::LayoutInfoSection("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::LayoutButtonFlowSection("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::LayoutSettingsSection("),
    ("src/ui/main_window_controls_layout_and_painting.cpp", "void QuickSiftApplicationImpl::LayoutStatusBar("),
    ("src/ui/main_window_chrome_and_messages.cpp", "LRESULT QuickSiftApplicationImpl::OnGetMinMaxInfo("),
    ("src/ui/document_and_menu_models.cpp", "void PaintDocumentChrome("),
    ("src/ui/document_and_menu_models.cpp", "RECT DocumentTitleCloseRect("),
    ("src/ui/document_and_menu_models.cpp", "std::optional<LRESULT> DocumentHitTest("),
    ("src/ui/document_and_menu_models.cpp", "void LayoutDocumentWindow("),
)


def verify_layout_constants_contracts(root: Path) -> None:
    """0.9.5.0 round 19: layout DIP values live in src/ui/ui_layout_constants.h (and
    the shared ui_layout_metrics.h); the layout helpers pass named constants, never
    integer literals, to DipToPx / px / Px or as a button fallback width."""
    header = strip_cpp(read(root, "src/ui/ui_layout_constants.h"))
    for token in ("namespace main_window", "namespace left_pane", "namespace status_bar", "namespace document",
                  "kMinTrackWidthDip", "kInfoCommentHeightDip", "kSettingsRowHeightDip", "kCloseLightDiameterDip",
                  "kButtonWidthDip"):
        if token not in header:
            fail(f"layout constants header is missing: {token}")
    if "src/ui/ui_layout_constants.h" not in read(root, "CMakeLists.txt"):
        fail("src/ui/ui_layout_constants.h is not registered in CMake")
    literal = re.compile(r"\b(?:DipToPx|px|Px)\(\s*(?:\w+\s*\?\s*)?\d|\?\s*\d+\s*:\s*\d+\s*\)|FlyoutButtonWidthPx\([^;]*,\s*\d+\s*\)")
    for relative, signature in LAYOUT_CONSTANT_FUNCTIONS:
        source = read(root, relative)
        if '#include "ui/ui_layout_constants.h"' not in source:
            fail(f"{relative} must include ui/ui_layout_constants.h")
        body = strip_cpp(function_body(source, signature))
        found = literal.search(body)
        if found:
            fail(f"magic layout number in {signature} ({relative}): {found.group(0)}; use ui_layout_constants.h")


def verify_app_state_split_contracts(root: Path) -> None:
    """0.9.5.0 round 19: QuickSiftApplicationImpl's plain state lives in cohesive
    structs (src/app/state/*.h) inherited privately; they hold data only (no methods,
    no COM objects, whose release order stays in the main class)."""
    header = read(root, "src/app/quicksift_application_internal.h")
    for name in APP_STATE_STRUCTS:
        if f"private state::{name}" not in header:
            fail(f"QuickSiftApplicationImpl must inherit state::{name} privately")
    state_dir = root / "src" / "app" / "state"
    found = set()
    for path in sorted(state_dir.glob("*.h")):
        text = strip_cpp(path.read_text(encoding="utf-8-sig"))
        found.update(re.findall(r"^struct (\w+State) \{", text, re.M))
        if "ComPtr<" in text:
            fail(f"COM objects stay in QuickSiftApplicationImpl (release order): {path.relative_to(root)}")
        for line in text.splitlines():
            if re.match(r"^\s+(?:static\s+)?[\w:<>,\s*&]+\s+[A-Z]\w*\([^)]*\)\s*(?:const)?\s*(?:noexcept)?\s*;\s*$", line):
                fail(f"state structs hold data only (method declared): {path.relative_to(root)}: {line.strip()}")
        if "src/app/state/" + path.name not in read(root, "CMakeLists.txt"):
            fail(f"state header is not registered in CMake: {path.name}")
    missing = set(APP_STATE_STRUCTS) - found
    if missing:
        fail("state structs are missing: " + ", ".join(sorted(missing)))


def verify_session_log_browser_contracts(root: Path) -> None:
    """0.9.5.0 round 20: the diagnostic log window can open previous session logs.
    Read-only (never deletes or writes), only QuickSift's own session-log names in the
    one Logs folder, reparse points skipped, bounded read, worker off the UI thread."""
    policy = read(root, "src/core/session_log_browser.h")
    for token in ("kMaxDisplayBytes", "kMaxListed", "candidate.reparsePoint", "currentSessionName",
                  "Kind::SessionLog"):
        if token not in policy:
            fail(f"session log browser policy is missing: {token}")
    log = strip_cpp(read(root, "src/diagnostics/diagnostic_log.cpp"))
    if 'root / L"Logs"' not in function_body(read(root, "src/diagnostics/diagnostic_log.cpp"), "fs::path SessionLogDirectory("):
        fail("SessionLogDirectory must be the one Logs folder under DataRootPath")
    reader = function_body(log, "SessionLogText ReadSessionLogTail(")
    for token in ("sl::IsBrowsableName(", "BrowsableLogsFolder()", "GENERIC_READ", "FILE_FLAG_OPEN_REPARSE_POINT",
                  "FILE_ATTRIBUTE_REPARSE_POINT", "sl::PlanTail("):
        if token not in reader:
            fail(f"ReadSessionLogTail is missing: {token}")
    if "GENERIC_WRITE" in reader or "DELETE" in reader.replace("FILE_SHARE_DELETE", ""):
        fail("ReadSessionLogTail must open logs read-only")
    if "FILE_ATTRIBUTE_REPARSE_POINT" not in function_body(log, "fs::path BrowsableLogsFolder("):
        fail("the session log browser must not follow a Logs folder that is a reparse point")
    controller = strip_cpp(read(root, "src/ui/session_log_browser_controller.cpp"))
    for forbidden in ("DeleteFile", "fs::remove", "std::filesystem::remove", "MoveFile", "CreateFileW", "GENERIC_WRITE"):
        if forbidden in controller:
            fail(f"the session log browser is read-only and goes through diagnostic_log: {forbidden}")
    for token in ("token = workerLifetime_.Issue()", "WM_APP_SESSION_LOG_WORKER_DONE", "ListPreviousSessionLogs()",
                  "ReadSessionLogTail(", "TrackDropdownMenuVerbatim(", "DocumentKind::SessionLog"):
        if token not in controller:
            fail(f"session log browser controller is missing: {token}")
    if "src/ui/session_log_browser_controller.cpp" not in read(root, "CMakeLists.txt") or \
            "src/core/session_log_browser.h" not in read(root, "CMakeLists.txt"):
        fail("session log browser files are not registered in CMake")
    app = strip_cpp(read(root, "src/app/quicksift_application.cpp"))
    if "StopSessionLogWorker()" not in function_body(app, "void QuickSiftApplicationImpl::StopAllWorkersForTeardown("):
        fail("teardown must join the session log worker")
    ids = read(root, "src/ui/ui_command_ids.h")
    for token in ("ID_DOCUMENT_PREVIOUS_SESSIONS", "ID_DOCUMENT_SESSION_LOG_FIRST", "ID_DOCUMENT_SESSION_LOG_LAST"):
        if token not in ids:
            fail(f"session log browser command id is missing from ui_command_ids.h: {token}")
    if "SessionLogBrowserChecks()" not in read(root, "scripts/checks/lifecycle_checks.cpp"):
        fail("lifecycle_checks must exercise the session log browser policy")


def verify_build_failure_help_contracts(root: Path) -> None:
    """0.9.5.0 round 20: a build failure prints a plain-language explanation
    (Build failed / What to do / Technical detail) and keeps a non-zero exit code."""
    helper = read(root, "scripts/build-failure-help.ps1")
    for token in ("function Write-QuickSiftFailure", "function Add-QuickSiftFailureHint", '"Build failed: "',
                  "'What to do:'", '"Technical detail: "'):
        if token not in helper:
            fail(f"build failure helper is missing: {token}")
    if any(ord(ch) > 127 for ch in helper):
        fail("scripts/build-failure-help.ps1 must stay ASCII (Windows PowerShell 5.1 reads it as ANSI)")
    for script in ("scripts/build.ps1", "scripts/verify-source.ps1", "scripts/verify-binary.ps1", "scripts/package-msix.ps1"):
        text = read(root, script)
        for token in (". (Join-Path $PSScriptRoot 'build-failure-help.ps1')", "Write-QuickSiftFailure $_", "exit 1"):
            if token not in text:
                fail(f"{script} must explain failures through build-failure-help.ps1: {token}")
    if "Add-QuickSiftFailureHint $Line" not in read(root, "scripts/build.ps1"):
        fail("build.ps1 must remember diagnostic lines for the failure explanation")
    for wrapper in ("build.cmd", "build-release.cmd", "open-in-visual-studio.cmd", "package-msix.bat"):
        text = read(root, wrapper)
        for token in ('set "QS_EXIT=%ERRORLEVEL%"', "exit /b %QS_EXIT%", ":no_powershell", "exit /b 9009"):
            if token not in text:
                fail(f"{wrapper} must keep the exit code and explain a missing PowerShell: {token}")


def verify_view_load_contracts(root: Path) -> None:
    """0.9.5.0 round 21 (t29u): Single View load-stall fixes stay in place."""
    if "src/core/view_load_policy.h" not in read(root, "CMakeLists.txt"):
        fail("CMake does not list src/core/view_load_policy.h")
    engine = strip_cpp(read(root, "src/work/background_work_engine.cpp"))
    full = function_body(engine, "bool Worker::DecodeFullJob(")
    if "!IsCancelled(job) && DecodeWithShell(" not in full:
        fail("DecodeFullJob must not run the uncancellable Shell fallback after cancellation/timeout")
    if "ViewDecodeInteractionEpoch(" not in function_body(engine, "void Worker::EnqueueViewDecode("):
        fail("view-lane decodes must not be cancelled by the pan/zoom interaction epoch")
    if "RunningViewJobIsStaleForLocked(job)" not in function_body(engine, "bool Worker::Enqueue("):
        fail("a stale running view job must not absorb a new foreground request")
    for signature in ("void Worker::AbandonJobWithoutBudget(", "void Worker::AbandonCancelledJob("):
        if "RefreshReadAheadGate()" not in function_body(engine, signature):
            fail(f"{signature} must re-evaluate the read-ahead gate")
    cache = strip_cpp(read(root, "src/ui/graphics_resources_and_image_cache.cpp"))
    if "ShouldRequestFullViewDecode(" not in function_body(cache, "BitmapEntry* QuickSiftApplicationImpl::GetOrRequestBitmap("):
        fail("the RAW full request must stop once the exact bucket holds a full-quality result")
    if "MaximumViewDecodeEdge()" not in function_body(cache, "int QuickSiftApplicationImpl::BucketFor("):
        fail("decode buckets must be capped by the device's maximum bitmap edge")
    integration = strip_cpp(read(root, "src/ui/catalog_loading_and_result_integration.cpp"))
    if function_body(integration, "void QuickSiftApplicationImpl::AdmitDecodedPixels(").count("RejectUndisplayableDecode(") < 2:
        fail("undisplayable decoded pixels must enter the bounded retry policy, not be dropped silently")
    canvas = strip_cpp(read(root, "src/ui/canvas_rendering_and_overlays.cpp"))
    if "singleViewStallWatch_.Observe(" not in function_body(canvas, "void QuickSiftApplicationImpl::RenderSingle("):
        fail("RenderSingle must feed the Single View stall watchdog")
    if "LogRateLimiter" not in function_body(canvas, "void QuickSiftApplicationImpl::LogSingleViewStall("):
        fail("the Single View stall log must be rate-limited")
    checks = read(root, "scripts/checks/view_load_checks.cpp")
    for token in ("DecodeBudgetChecks()", "StallWatchChecks()", "StaleRunningJobChecks()"):
        if token not in checks:
            fail(f"view_load_checks must run {token}")


def verify_filmstrip_contracts(root: Path) -> None:
    """Round 22: Single View filmstrip audit guards."""
    app = strip_cpp(read(root, "src/app/quicksift_application.cpp"))
    canvas = strip_cpp(read(root, "src/ui/canvas_rendering_and_overlays.cpp"))
    target = "filmstrip::ThumbnailTarget(ThumbnailDecodeTarget())"
    if target not in function_body(app, "void QuickSiftApplicationImpl::PrefetchFilmstrip("):
        fail("PrefetchFilmstrip must request the grid thumbnail target (shared cache)")
    render = function_body(canvas, "void QuickSiftApplicationImpl::RenderFilmstrip(")
    if target not in render:
        fail("RenderFilmstrip must look up the grid thumbnail target")
    if "ComPtr<ID2D1SolidColorBrush>" in render.replace("ComPtr<ID2D1SolidColorBrush>& brush", ""):
        fail("RenderFilmstrip must reuse cached brushes, not create them per frame")
    if "palette.accent" not in render or "palette.border" not in render:
        fail("RenderFilmstrip borders must follow the theme palette")
    if "SingleImageArea(" not in function_body(canvas, "void QuickSiftApplicationImpl::RenderSingle("):
        fail("RenderSingle must use the shared (filmstrip-aware) image area")
    view = strip_cpp(read(root, "src/ui/view_state_controller.cpp"))
    if "SingleImageArea(" not in function_body(view, "D2D1_RECT_F QuickSiftApplicationImpl::ViewAreaForPath("):
        fail("ViewAreaForPath must reserve the open filmstrip band")
    cache = strip_cpp(read(root, "src/ui/graphics_resources_and_image_cache.cpp"))
    discard = function_body(cache, "void QuickSiftApplicationImpl::DiscardDeviceResources(")
    for token in ("shellFallbackCache_.clear()", "filmstripBackgroundBrush_.Reset()",
                  "filmstripActiveBrush_.Reset()", "filmstripInactiveBrush_.Reset()"):
        if token not in discard:
            fail(f"DiscardDeviceResources must run {token}")
    nav = strip_cpp(read(root, "src/ui/navigation_input_and_session.cpp"))
    if "TakeWheelSteps(" not in function_body(nav, "void QuickSiftApplicationImpl::OnCanvasWheel("):
        fail("wheel over the filmstrip must step images")
    if "FilmstripContains(" not in function_body(nav, "void QuickSiftApplicationImpl::OnCanvasDoubleClick("):
        fail("a double-click on the filmstrip must not toggle zoom")
    if 'L"Filmstrip"' not in read(root, "src/ui/navigation_input_and_session.cpp"):
        fail("the filmstrip preference must be saved in the session")
    engine = strip_cpp(read(root, "src/work/background_work_engine.cpp"))
    if "ThumbnailDecodeAdmitted(" not in function_body(engine, "WorkJob Worker::PopWork("):
        fail("filmstrip thumbnail decodes must share the one-thumbnail cap during view load")
    # Round 23: fade, decode window, badges, dashed blur outline.
    if "SyncFilmstripMotion(" not in function_body(app, "void QuickSiftApplicationImpl::UpdateAnimations("):
        fail("the animation tick must drive the filmstrip fade through SyncFilmstripMotion")
    if "SyncFilmstripMotion(" not in function_body(app, "void QuickSiftApplicationImpl::ToggleFilmstrip("):
        fail("ToggleFilmstrip must start the fade at once")
    set_mode = function_body(nav, "void QuickSiftApplicationImpl::SetMode(")
    if "SyncFilmstripMotion(" not in set_mode or "PublishFilmstripDecodeWindow(" not in set_mode:
        fail("SetMode must sync the filmstrip fade and drop strip decodes outside Single View")
    if "filmstripOpacity_" in function_body(app, "bool QuickSiftApplicationImpl::FilmstripContains("):
        fail("filmstrip hit-testing must follow the logical state, not the animated opacity")
    prefetch = function_body(app, "void QuickSiftApplicationImpl::PrefetchFilmstrip(")
    publish_at = prefetch.find("PublishFilmstripDecodeWindow(")
    request_at = prefetch.find("GetOrRequestBitmap(")
    if publish_at < 0 or request_at < 0 or publish_at > request_at:
        fail("PrefetchFilmstrip must publish the decode window before requesting cells")
    if "FilmstripDecodeDropped(" not in function_body(engine, "bool Worker::IsCancelled("):
        fail("in-flight filmstrip decodes outside the window must be cancelled")
    perf = strip_cpp(read(root, "src/work/background_performance_controller.cpp"))
    window_body = function_body(perf, "void Worker::SetFilmstripDecodeWindow(")
    if "pending_.erase(" not in window_body or "RefreshReadAheadGate()" not in window_body:
        fail("dropped filmstrip decodes must release their pending keys and re-evaluate the read-ahead gate")
    if "filmstrip::DecodeDropped(" not in function_body(perf, "bool Worker::FilmstripDecodeDropped("):
        fail("the filmstrip drop rule must come from core/filmstrip_policy.h")
    badges = function_body(canvas, "void QuickSiftApplicationImpl::DrawThumbnailBadges(const PhotoItem& photo, D2D1_RECT_F area,")
    if "std::vector" in badges or "Tr(" in badges:
        fail("DrawThumbnailBadges must not allocate per frame")
    if "DrawThumbnailBadges(" not in render or "blurOutlineStrokeStyle_" not in render:
        fail("the filmstrip must reuse the grid badges and the dashed blur outline")
    if "blurOutlineStrokeStyle_" not in function_body(canvas, "void QuickSiftApplicationImpl::RenderThumbnails("):
        fail("the grid's blurry-photo outline must be dashed")
    for token in ("blurOutlineBrush_.Reset()", "blurOutlineStrokeStyle_.Reset()"):
        if token not in discard:
            fail(f"DiscardDeviceResources must run {token}")
    theme = strip_cpp(read(root, "src/ui/app_theme_documents_and_localization.cpp"))
    if "blurOutlineBrush_.Reset()" not in function_body(theme, "void QuickSiftApplicationImpl::ApplyTheme("):
        fail("ApplyTheme must recreate the theme-dependent blur outline brush")
    checks = read(root, "scripts/checks/filmstrip_checks.cpp")
    for token in ("CheckWindow()", "CheckHitTesting()", "CheckGeometry()", "CheckWheel()", "CheckScheduling()",
                  "CheckFade()", "CheckDecodeWindow()", "CheckBadges()", "CheckBlurOutline()"):
        if token not in checks:
            fail(f"filmstrip_checks must run {token}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        verify(args.source_dir.resolve())
    except Exception as error:
        print(f"QuickSift portable source verification failed: {error}")
        return 1
    print("QuickSift portable source verification passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
