//go:build windows

package main

import (
	"bytes"
	"crypto/sha256"
	"embed"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const (
	appVersion      = "1.0.0"
	pythonURLx64    = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
	pythonSHA256x64 = "67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb" // pragma: allowlist secret (public installer SHA-256)
	// Official 32-bit installer; signature checked with the python.org Sigstore bundle
	// (identity thomas@python.org) before pinning.
	pythonURLx86    = "https://www.python.org/ftp/python/3.12.10/python-3.12.10.exe"
	pythonSHA256x86 = "fdfe385b94f5b8785a0226a886979527fd26eb65defdbf29992fd22cc4b0e31e" // pragma: allowlist secret (public installer SHA-256)

	JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
	JOB_OBJECT_LIMIT_BREAKAWAY_OK      = 0x00000800
	JobObjectExtendedLimitInformation  = 9
	PROCESS_SET_QUOTA                  = 0x0100
	PROCESS_TERMINATE                  = 0x0001

	// Keep in sync with ALREADY_RUNNING_EXIT_CODE in feature_app_instance.py.
	alreadyRunningExitCode = 75
)

//go:embed app.py
var appSource []byte

//go:embed logger_core.py
var coreSource []byte

//go:embed cat_control.py
var catSource []byte

//go:embed rotor_control.py
var rotorControlSource []byte

//go:embed hamlib_update.py
var hamlibUpdateSource []byte

//go:embed update_check.py
var updateCheckSource []byte

//go:embed external_logging.py
var externalLoggingSource []byte

//go:embed qso_duplicates.py
var qsoDuplicatesSource []byte

//go:embed local_ports.py
var localPortsSource []byte

//go:embed sync_write_buffer.py
var syncWriteBufferSource []byte

//go:embed qso_tree_view.py
var qsoTreeViewSource []byte

//go:embed wavelog_gate.py
var wavelogGateSource []byte

//go:embed dx_cluster.py
var dxClusterSource []byte

//go:embed callbook.py
var callbookSource []byte

//go:embed ui_preferences.py
var uiPreferencesSource []byte

//go:embed usage_stats.py
var usageStatsSource []byte

//go:embed notifications.py
var notificationsSource []byte

//go:embed xota.py
var xotaSource []byte

//go:embed data_backup.py
var dataBackupSource []byte

//go:embed whats_new.py
var whatsNewSource []byte

//go:embed wsjtx_sync.py
var wsjtxSyncSource []byte

//go:embed dialogs.py
var dialogsSource []byte

//go:embed app_common.py
var appCommonSource []byte

//go:embed ui_theme.py
var uiThemeSource []byte

//go:embed qsl_client.py
var qslClientSource []byte

//go:embed qsl_storage.py
var qslStorageSource []byte

//go:embed qsl_qso.py
var qslQsoSource []byte

//go:embed qsl_sync.py
var qslSyncSource []byte

//go:embed qsl_recipient.py
var qslRecipientSource []byte

//go:embed qsl_templates.py
var qslTemplatesSource []byte

//go:embed qsl_renderer.py
var qslRendererSource []byte

//go:embed qsl_delivery.py
var qslDeliverySource []byte

//go:embed qsl_background.py
var qslBackgroundSource []byte

//go:embed qsl_eqsl.py
var qslEqslSource []byte

//go:embed online_services.py
var onlineServicesSource []byte

//go:embed clublog_key.py
var clublogKeySource []byte

//go:embed feature_*.py
var featureFS embed.FS

//go:embed cty.dat
var ctyData []byte

//go:embed assets/da6it-logo.webp
var da6itLogo []byte

//go:embed assets/da6it-icon.png
var da6itIcon []byte

// Hamlib is prepared by scripts/prepare-hamlib-windows.ps1 before go build.
// The official archive is pinned and SHA-256 verified by that script.
//
// Only the directory of the target architecture exists at build time
// (windows-x64 or windows-x86); scripts/build-windows.ps1 removes the other one.
//
//go:embed build/embedded/hamlib/windows-*
var hamlibFS embed.FS

// Pillow is staged by scripts/build-windows.ps1. It is embedded next to the
// Python sources, so QRZ station photos work without a system-wide install.
//
//go:embed all:build/embedded/python-packages/windows-*-release
var pythonPackagesFS embed.FS

// windowsArch is the package architecture of this launcher: "x86" for the
// 32-bit build (GOARCH=386), otherwise "x64".
func windowsArch() string {
	if runtime.GOARCH == "386" {
		return "x86"
	}
	return "x64"
}

func pythonInstaller() (url, sha string) {
	if windowsArch() == "x86" {
		return pythonURLx86, pythonSHA256x86
	}
	return pythonURLx64, pythonSHA256x64
}

var hamlibFileNames = buildHamlibFileNames()

func buildHamlibFileNames() []string {
	gccRuntime, readme := "libgcc_s_seh-1.dll", "README.w64-bin.txt"
	if windowsArch() == "x86" {
		gccRuntime, readme = "libgcc_s_dw2-1.dll", "README.w32-bin.txt"
	}
	return []string{
		"rigctld.exe",
		"rotctld.exe",
		"libhamlib-4.dll",
		"libusb-1.0.dll",
		gccRuntime,
		"libwinpthread-1.dll",
		"COPYING.txt",
		"COPYING.LIB.txt",
		"LICENSE.txt",
		"AUTHORS.txt",
		"README.md.txt",
		readme,
		"HAMLIB_VERSION.txt",
	}
}

func featureFileNames() ([]string, error) {
	names, err := fs.Glob(featureFS, "feature_*.py")
	if err != nil {
		return nil, fmt.Errorf("Feature-Module konnten nicht aufgelistet werden: %w", err)
	}
	if len(names) == 0 {
		return nil, fmt.Errorf("keine feature_*.py Module im Build gefunden")
	}
	return names, nil
}

type IO_COUNTERS struct {
	ReadOperationCount, WriteOperationCount, OtherOperationCount uint64
	ReadTransferCount, WriteTransferCount, OtherTransferCount    uint64
}

type JOBOBJECT_BASIC_LIMIT_INFORMATION struct {
	PerProcessUserTimeLimit int64
	PerJobUserTimeLimit     int64
	LimitFlags              uint32
	MinimumWorkingSetSize   uintptr
	MaximumWorkingSetSize   uintptr
	ActiveProcessLimit      uint32
	Affinity                uintptr
	PriorityClass           uint32
	SchedulingClass         uint32
}

type JOBOBJECT_EXTENDED_LIMIT_INFORMATION struct {
	BasicLimitInformation JOBOBJECT_BASIC_LIMIT_INFORMATION
	IoInfo                IO_COUNTERS
	ProcessMemoryLimit    uintptr
	JobMemoryLimit        uintptr
	PeakProcessMemoryUsed uintptr
	PeakJobMemoryUsed     uintptr
}

var (
	kernel32                     = syscall.NewLazyDLL("kernel32.dll")
	procCreateJobObjectW         = kernel32.NewProc("CreateJobObjectW")
	procSetInformationJobObject  = kernel32.NewProc("SetInformationJobObject")
	procAssignProcessToJobObject = kernel32.NewProc("AssignProcessToJobObject")
	procGetCurrentProcess        = kernel32.NewProc("GetCurrentProcess")
	procOpenProcess              = kernel32.NewProc("OpenProcess")
	procCloseHandle              = kernel32.NewProc("CloseHandle")
)

func messageBox(title, text string, flags uintptr) {
	user32 := syscall.NewLazyDLL("user32.dll")
	proc := user32.NewProc("MessageBoxW")
	t, _ := syscall.UTF16PtrFromString(title)
	x, _ := syscall.UTF16PtrFromString(text)
	proc.Call(0, uintptr(unsafe.Pointer(x)), uintptr(unsafe.Pointer(t)), flags)
}

func download(url, target string) error {
	client := &http.Client{Timeout: 5 * time.Minute}
	resp, err := client.Get(url)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	f, err := os.Create(target)
	if err != nil {
		return err
	}
	_, copyErr := io.Copy(f, resp.Body)
	closeErr := f.Close()
	if copyErr != nil {
		return copyErr
	}
	return closeErr
}

func verifySHA256(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return err
	}
	got := hex.EncodeToString(h.Sum(nil))
	_, want := pythonInstaller()
	if !strings.EqualFold(got, want) {
		return fmt.Errorf("Pruefsumme stimmt nicht (erhalten %s)", got)
	}
	return nil
}

func ensurePython(runtimeDir string) error {
	pythonw := filepath.Join(runtimeDir, "pythonw.exe")
	if _, err := os.Stat(pythonw); err == nil {
		return nil
	}

	messageBox("DA6IT.de Wavelog Offline Logger",
		"Beim ersten Start wird einmalig die offizielle Python-Laufzeit von python.org geladen.\n\n"+
			"Sie wird ausschließlich privat unter deinem Windows-Benutzerprofil fuer DA6IT.de eingerichtet. "+
			"Es wird nichts in PATH eingetragen und kein systemweites Python benoetigt.\n\n"+
			"Danach funktioniert das Offline-Logging ohne Internet.", 0x40)

	_ = os.RemoveAll(runtimeDir)
	if err := os.MkdirAll(runtimeDir, 0755); err != nil {
		return err
	}

	installerURL, _ := pythonInstaller()
	installer := filepath.Join(os.TempDir(), "da6it-python-3.12.10-"+windowsArch()+".exe")
	defer os.Remove(installer)
	if err := download(installerURL, installer); err != nil {
		return fmt.Errorf("Python-Download fehlgeschlagen: %w", err)
	}
	if err := verifySHA256(installer); err != nil {
		return fmt.Errorf("Python-Download ungueltig: %w", err)
	}

	args := []string{
		"/quiet",
		"InstallAllUsers=0",
		"TargetDir=" + runtimeDir,
		"Include_launcher=0",
		"InstallLauncherAllUsers=0",
		"AssociateFiles=0",
		"Shortcuts=0",
		"PrependPath=0",
		"Include_test=0",
		"Include_doc=0",
		"Include_pip=0",
		"Include_tcltk=1",
		"Include_dev=0",
		"Include_debug=0",
	}
	cmd := exec.Command(installer, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	if out, err := cmd.CombinedOutput(); err != nil {
		return fmt.Errorf("Python-Laufzeit konnte nicht eingerichtet werden: %v (%s)", err, string(out))
	}
	if _, err := os.Stat(pythonw); err != nil {
		return fmt.Errorf("pythonw.exe fehlt nach der Einrichtung")
	}

	// Verify that the modules needed by the desktop app are present.
	check := exec.Command(filepath.Join(runtimeDir, "python.exe"), "-c", "import tkinter, sqlite3; print('ok')")
	check.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	if out, err := check.CombinedOutput(); err != nil {
		return fmt.Errorf("Python-Desktopmodule fehlen: %v (%s)", err, string(out))
	}
	return nil
}

func writeAppFiles(appDir string) error {
	if err := os.MkdirAll(appDir, 0755); err != nil {
		return err
	}
	versionPath := filepath.Join(appDir, "VERSION")
	oldVersion, _ := os.ReadFile(versionPath)
	hamlibDir := filepath.Join(appDir, "hamlib")
	if strings.TrimSpace(string(oldVersion)) == appVersion && appFilesComplete(appDir, hamlibDir) && embeddedAppFilesMatch(appDir) {
		return nil
	}
	if err := os.WriteFile(filepath.Join(appDir, "app.py"), appSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "logger_core.py"), coreSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "cat_control.py"), catSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "rotor_control.py"), rotorControlSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "hamlib_update.py"), hamlibUpdateSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "update_check.py"), updateCheckSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "external_logging.py"), externalLoggingSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qso_duplicates.py"), qsoDuplicatesSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "local_ports.py"), localPortsSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "sync_write_buffer.py"), syncWriteBufferSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qso_tree_view.py"), qsoTreeViewSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "wavelog_gate.py"), wavelogGateSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "dx_cluster.py"), dxClusterSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "callbook.py"), callbookSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "ui_preferences.py"), uiPreferencesSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "usage_stats.py"), usageStatsSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "notifications.py"), notificationsSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "xota.py"), xotaSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "data_backup.py"), dataBackupSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "whats_new.py"), whatsNewSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "wsjtx_sync.py"), wsjtxSyncSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "dialogs.py"), dialogsSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "app_common.py"), appCommonSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "ui_theme.py"), uiThemeSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_client.py"), qslClientSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_storage.py"), qslStorageSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_qso.py"), qslQsoSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_sync.py"), qslSyncSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_recipient.py"), qslRecipientSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_templates.py"), qslTemplatesSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_renderer.py"), qslRendererSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_delivery.py"), qslDeliverySource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_background.py"), qslBackgroundSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "qsl_eqsl.py"), qslEqslSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "online_services.py"), onlineServicesSource, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(appDir, "clublog_key.py"), clublogKeySource, 0644); err != nil {
		return err
	}
	featureNames, err := featureFileNames()
	if err != nil {
		return err
	}
	for _, name := range featureNames {
		data, err := featureFS.ReadFile(name)
		if err != nil {
			return fmt.Errorf("Feature-Modul %s fehlt im Build: %w", name, err)
		}
		if err := os.WriteFile(filepath.Join(appDir, name), data, 0644); err != nil {
			return err
		}
	}
	if err := os.WriteFile(filepath.Join(appDir, "cty.dat"), ctyData, 0644); err != nil {
		return err
	}
	assetsDir := filepath.Join(appDir, "assets")
	if err := os.MkdirAll(assetsDir, 0755); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(assetsDir, "da6it-logo.webp"), da6itLogo, 0644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(assetsDir, "da6it-icon.png"), da6itIcon, 0644); err != nil {
		return err
	}
	if err := os.MkdirAll(hamlibDir, 0755); err != nil {
		return err
	}
	for _, name := range hamlibFileNames {
		embeddedPath := "build/embedded/hamlib/windows-" + windowsArch() + "/" + name
		data, err := hamlibFS.ReadFile(embeddedPath)
		if err != nil {
			return fmt.Errorf("Hamlib-Datei %s fehlt im Build: %w", name, err)
		}
		mode := os.FileMode(0644)
		if strings.HasSuffix(strings.ToLower(name), ".exe") {
			mode = 0755
		}
		if err := os.WriteFile(filepath.Join(hamlibDir, name), data, mode); err != nil {
			return err
		}
	}
	packageRoot := "build/embedded/python-packages/windows-" + windowsArch() + "-release"
	if err := fs.WalkDir(pythonPackagesFS, packageRoot, func(embeddedPath string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if embeddedPath == packageRoot {
			return nil
		}
		relative, err := filepath.Rel(filepath.FromSlash(packageRoot), filepath.FromSlash(embeddedPath))
		if err != nil {
			return err
		}
		target := filepath.Join(appDir, relative)
		if entry.IsDir() {
			return os.MkdirAll(target, 0755)
		}
		data, err := pythonPackagesFS.ReadFile(embeddedPath)
		if err != nil {
			return err
		}
		if err := os.MkdirAll(filepath.Dir(target), 0755); err != nil {
			return err
		}
		return os.WriteFile(target, data, 0644)
	}); err != nil {
		return fmt.Errorf("eingebettete Python-Pakete fehlen: %w", err)
	}
	return os.WriteFile(versionPath, []byte(appVersion+"\n"), 0644)
}

func appFilesComplete(appDir, hamlibDir string) bool {
	required := []string{
		filepath.Join(appDir, "app.py"),
		filepath.Join(appDir, "logger_core.py"),
		filepath.Join(appDir, "cat_control.py"),
		filepath.Join(appDir, "rotor_control.py"),
		filepath.Join(appDir, "hamlib_update.py"),
		filepath.Join(appDir, "update_check.py"),
		filepath.Join(appDir, "external_logging.py"),
		filepath.Join(appDir, "qso_duplicates.py"),
		filepath.Join(appDir, "local_ports.py"),
		filepath.Join(appDir, "sync_write_buffer.py"),
		filepath.Join(appDir, "qso_tree_view.py"),
		filepath.Join(appDir, "dx_cluster.py"),
		filepath.Join(appDir, "callbook.py"),
		filepath.Join(appDir, "ui_preferences.py"),
		filepath.Join(appDir, "usage_stats.py"),
		filepath.Join(appDir, "notifications.py"),
		filepath.Join(appDir, "xota.py"),
		filepath.Join(appDir, "data_backup.py"),
		filepath.Join(appDir, "whats_new.py"),
		filepath.Join(appDir, "wsjtx_sync.py"),
		filepath.Join(appDir, "dialogs.py"),
		filepath.Join(appDir, "app_common.py"),
		filepath.Join(appDir, "ui_theme.py"),
		filepath.Join(appDir, "qsl_client.py"),
		filepath.Join(appDir, "qsl_storage.py"),
		filepath.Join(appDir, "qsl_qso.py"),
		filepath.Join(appDir, "qsl_sync.py"),
		filepath.Join(appDir, "qsl_recipient.py"),
		filepath.Join(appDir, "qsl_templates.py"),
		filepath.Join(appDir, "qsl_renderer.py"),
		filepath.Join(appDir, "qsl_delivery.py"),
		filepath.Join(appDir, "qsl_background.py"),
		filepath.Join(appDir, "qsl_eqsl.py"),
		filepath.Join(appDir, "online_services.py"),
		filepath.Join(appDir, "clublog_key.py"),
		filepath.Join(appDir, "cty.dat"),
		filepath.Join(appDir, "assets", "da6it-logo.webp"),
		filepath.Join(appDir, "assets", "da6it-icon.png"),
		filepath.Join(appDir, "PIL", "__init__.py"),
		filepath.Join(appDir, "truststore", "__init__.py"),
		filepath.Join(appDir, "certifi", "__init__.py"),
		filepath.Join(appDir, "certifi", "cacert.pem"),
	}
	featureNames, err := featureFileNames()
	if err != nil {
		return false
	}
	for _, name := range featureNames {
		required = append(required, filepath.Join(appDir, name))
	}
	for _, name := range hamlibFileNames {
		required = append(required, filepath.Join(hamlibDir, name))
	}
	for _, path := range required {
		if info, err := os.Stat(path); err != nil || info.IsDir() || info.Size() == 0 {
			return false
		}
	}
	return true
}

func embeddedAppFilesMatch(appDir string) bool {
	embeddedFiles := map[string][]byte{
		"app.py":              appSource,
		"logger_core.py":      coreSource,
		"cat_control.py":      catSource,
		"rotor_control.py":    rotorControlSource,
		"hamlib_update.py":    hamlibUpdateSource,
		"update_check.py":     updateCheckSource,
		"external_logging.py": externalLoggingSource,
		"qso_duplicates.py":  qsoDuplicatesSource,
		"local_ports.py":      localPortsSource,
		"sync_write_buffer.py": syncWriteBufferSource,
		"qso_tree_view.py":     qsoTreeViewSource,
		"wavelog_gate.py":      wavelogGateSource,
		"dx_cluster.py":       dxClusterSource,
		"callbook.py":         callbookSource,
		"ui_preferences.py":   uiPreferencesSource,
		"usage_stats.py":      usageStatsSource,
		"notifications.py":    notificationsSource,
		"xota.py":             xotaSource,
		"data_backup.py":      dataBackupSource,
		"whats_new.py":        whatsNewSource,
		"wsjtx_sync.py":       wsjtxSyncSource,
		"dialogs.py":          dialogsSource,
		"app_common.py":       appCommonSource,
		"ui_theme.py":         uiThemeSource,
		"qsl_client.py":       qslClientSource,
		"qsl_storage.py":      qslStorageSource,
		"qsl_qso.py":          qslQsoSource,
		"qsl_sync.py":         qslSyncSource,
		"qsl_recipient.py":      qslRecipientSource,
		"qsl_templates.py":       qslTemplatesSource,
		"qsl_renderer.py":        qslRendererSource,
		"qsl_delivery.py":        qslDeliverySource,
		"qsl_eqsl.py":            qslEqslSource,
		"online_services.py":     onlineServicesSource,
		"clublog_key.py":         clublogKeySource,
		"cty.dat":             ctyData,
		filepath.Join("assets", "da6it-logo.webp"): da6itLogo,
		filepath.Join("assets", "da6it-icon.png"):  da6itIcon,
	}
	for name, expected := range embeddedFiles {
		current, err := os.ReadFile(filepath.Join(appDir, name))
		if err != nil || !bytes.Equal(current, expected) {
			return false
		}
	}
	featureNames, err := featureFileNames()
	if err != nil {
		return false
	}
	for _, name := range featureNames {
		expected, err := featureFS.ReadFile(name)
		if err != nil {
			return false
		}
		current, err := os.ReadFile(filepath.Join(appDir, name))
		if err != nil || !bytes.Equal(current, expected) {
			return false
		}
	}
	return true
}

func createKillJob() uintptr {
	h, _, _ := procCreateJobObjectW.Call(0, 0)
	if h == 0 {
		return 0
	}
	info := JOBOBJECT_EXTENDED_LIMIT_INFORMATION{}
	info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK
	r, _, _ := procSetInformationJobObject.Call(
		h,
		JobObjectExtendedLimitInformation,
		uintptr(unsafe.Pointer(&info)),
		unsafe.Sizeof(info),
	)
	if r == 0 {
		procCloseHandle.Call(h)
		return 0
	}
	return h
}

func assignPidToJob(job uintptr, pid int) bool {
	if job == 0 {
		return false
	}
	ph, _, _ := procOpenProcess.Call(PROCESS_SET_QUOTA|PROCESS_TERMINATE, 0, uintptr(uint32(pid)))
	if ph == 0 {
		return false
	}
	defer procCloseHandle.Call(ph)
	r, _, _ := procAssignProcessToJobObject.Call(job, ph)
	return r != 0
}

func assignCurrentProcessToJob(job uintptr) bool {
	if job == 0 {
		return false
	}
	current, _, _ := procGetCurrentProcess.Call()
	if current == 0 {
		return false
	}
	r, _, _ := procAssignProcessToJobObject.Call(job, current)
	return r != 0
}

func main() {
	local := os.Getenv("LOCALAPPDATA")
	if local == "" {
		home, _ := os.UserHomeDir()
		local = home
	}
	base := filepath.Join(local, "AFU-Tools", "WavelogOfflineLogger")
	// The 32-bit build keeps its own Python runtime and app folder, so an x64
	// and an x86 launcher on the same PC never mix binaries.
	archSuffix := ""
	if windowsArch() == "x86" {
		archSuffix = "-x86"
	}
	runtimeDir := filepath.Join(base, "runtime", "python312"+archSuffix)
	appDir := filepath.Join(base, "app-v"+strings.ReplaceAll(appVersion, ".", "")+archSuffix)

	if err := writeAppFiles(appDir); err != nil {
		messageBox("DA6IT.de Logger - Startfehler", "Programmdateien konnten nicht vorbereitet werden:\n"+err.Error(), 0x10)
		return
	}
	if err := ensurePython(runtimeDir); err != nil {
		messageBox("DA6IT.de Logger - Startfehler", err.Error()+"\n\nBeim naechsten Start wird erneut versucht.", 0x10)
		return
	}

	pythonw := filepath.Join(runtimeDir, "pythonw.exe")
	appPath := filepath.Join(appDir, "app.py")
	launcherPath, err := os.Executable()
	if err != nil {
		messageBox("DA6IT.de Logger - Startfehler", "Pfad der gestarteten Programmdatei konnte nicht bestimmt werden:\n"+err.Error(), 0x10)
		return
	}
	launcherPath, err = filepath.Abs(launcherPath)
	if err != nil {
		messageBox("DA6IT.de Logger - Startfehler", "Pfad der gestarteten Programmdatei konnte nicht normalisiert werden:\n"+err.Error(), 0x10)
		return
	}
	cmd := exec.Command(pythonw, appPath)
	cmd.Dir = appDir
	cmd.Env = append(
		os.Environ(),
		"PYTHONUTF8=1",
		"PYTHONDONTWRITEBYTECODE=1",
		"WAVELOG_LAUNCHER_PATH="+launcherPath,
		fmt.Sprintf("WAVELOG_LAUNCHER_PID=%d", os.Getpid()),
	)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}

	job := createKillJob()

	if err := cmd.Start(); err != nil {
		if job != 0 {
			procCloseHandle.Call(job)
		}
		messageBox("DA6IT.de Logger - Startfehler", "Desktop-App konnte nicht gestartet werden:\n"+err.Error(), 0x10)
		return
	}

	// Keep only Python and its normal children in the kill-on-close job.
	// The Go launcher itself deliberately stays outside the job so it can
	// perform the update hand-off after Python has exited.
	if job != 0 {
		_ = assignPidToJob(job, cmd.Process.Pid)
	}

	err = cmd.Wait()

	// Python is gone now. Closing the job terminates any leftover children
	// such as rigctld while the Go launcher remains alive.
	if job != 0 {
		procCloseHandle.Call(job)
		job = 0
	}

	// app.py exits with this code when another logger process of the same
	// Windows user is already running and was asked to show its window. A
	// pending update hand-off belongs to that instance's launcher, so this
	// second launcher must neither consume it nor report a failed start.
	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) && exitErr.ExitCode() == alreadyRunningExitCode {
		return
	}

	updatesDir := filepath.Join(base, "updates")
	pendingPath := filepath.Join(updatesDir, "pending-update.txt")
	if pendingData, readErr := os.ReadFile(pendingPath); readErr == nil {
		packagePath := strings.TrimSpace(string(pendingData))
		_ = os.Remove(pendingPath)

		if packagePath == "" {
			messageBox("DA6IT.de Logger - Updatefehler", "Das vorbereitete Update-Paket ist leer.", 0x10)
			return
		}
		if info, statErr := os.Stat(packagePath); statErr != nil || info.IsDir() || info.Size() <= 0 {
			messageBox("DA6IT.de Logger - Updatefehler", "Das vorbereitete Update-Paket fehlt:\n"+packagePath, 0x10)
			return
		}

		helperPath := filepath.Join(updatesDir, "apply-update.ps1")
		if info, statErr := os.Stat(helperPath); statErr != nil || info.IsDir() || info.Size() <= 0 {
			messageBox("DA6IT.de Logger - Updatefehler", "Der Update-Helper fehlt:\n"+helperPath, 0x10)
			return
		}

		windowsRoot := os.Getenv("SystemRoot")
		if windowsRoot == "" {
			windowsRoot = os.Getenv("WINDIR")
		}
		if windowsRoot == "" {
			windowsRoot = `C:\Windows`
		}
		powershellPath := filepath.Join(
			windowsRoot,
			"System32",
			"WindowsPowerShell",
			"v1.0",
			"powershell.exe",
		)
		if info, statErr := os.Stat(powershellPath); statErr != nil || info.IsDir() {
			messageBox("DA6IT.de Logger - Updatefehler", "Windows PowerShell wurde nicht gefunden:\n"+powershellPath, 0x10)
			return
		}

		logPath := filepath.Join(updatesDir, "update.log")
		if logFile, logErr := os.OpenFile(logPath, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0644); logErr == nil {
			fmt.Fprintf(
				logFile,
				"%s Launcher starting updater | LauncherPID=%d | Target=%s | Package=%s\n",
				time.Now().Format(time.RFC3339Nano),
				os.Getpid(),
				launcherPath,
				packagePath,
			)
			_ = logFile.Close()
		}

		updateCmd := exec.Command(
			powershellPath,
			"-NoProfile",
			"-ExecutionPolicy", "Bypass",
			"-File", helperPath,
			"-ProcessId", fmt.Sprintf("%d", os.Getpid()),
			"-Target", launcherPath,
			"-Package", packagePath,
			"-Log", logPath,
		)
		updateCmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}

		if startErr := updateCmd.Start(); startErr != nil {
			messageBox("DA6IT.de Logger - Updatefehler", "Der Update-Helper konnte nicht gestartet werden:\n"+startErr.Error(), 0x10)
			return
		}

		if logFile, logErr := os.OpenFile(logPath, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0644); logErr == nil {
			fmt.Fprintf(
				logFile,
				"%s Launcher started updater | HelperPID=%d\n",
				time.Now().Format(time.RFC3339Nano),
				updateCmd.Process.Pid,
			)
			_ = logFile.Close()
		}

		return
	} else if !os.IsNotExist(readErr) {
		messageBox("DA6IT.de Logger - Updatefehler", "Update-Uebergabe konnte nicht gelesen werden:\n"+readErr.Error(), 0x10)
		return
	}

	if err != nil {
		logPath := filepath.Join(base, "startup.log")
		messageBox("DA6IT.de Logger", "Die Anwendung wurde unerwartet beendet.\n\nDetails stehen ggf. in:\n"+logPath, 0x10)
	}
}
