; BookRAG Windows 安裝包（Inno Setup 6）—— §13.1 / TASKS 6.4
;
; 編譯：
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DMyAppVersion=1.0.0 installer\bookrag.iss
;
; 或者由 scripts/make_installer.sh 自動叫。
;
; ⚠️ 前提：先跑 `python scripts\build_app.py`（PyInstaller onedir）出 dist\BookRAG\

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#define MyAppName "BookRAG"
#define MyAppPublisher "BookRAG"
#define MyAppExeName "BookRAG.exe"
; 目標係「一個動作」安裝（§13.2）
#define MyAppURL "https://calibre-ebook.com/download"

[Setup]
AppId={{8E4C1F2A-3B7D-4C5E-9A61-2F0B7C4D8E31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
; 唔要管理員權限就裝落用戶目錄（長者唔識處理 UAC 彈窗）
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename={#MyAppName}_{#MyAppVersion}_setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; 唔要黑色命令視窗（陷阱 16）
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "chinesetraditional"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面建立捷徑"; GroupDescription: "額外選項:"

[Files]
; PyInstaller onedir 嘅整個資料夾
Source: "..\dist\{#MyAppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即開啟 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
// 檢查 WebView2 Runtime（陷阱 14）—— 冇嘅話介面會爛，要提示用戶裝
function IsWebView2Installed(): Boolean;
var
  Version: String;
begin
  Result :=
    RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) or
    RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) or
    RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version);
end;

procedure InitializeWizard();
begin
  if not IsWebView2Installed() then
  begin
    MsgBox('你部電腦缺少「Microsoft Edge WebView2」組件，程式介面會顯示唔正常。' + #13#10 + #13#10 +
           '解決方法：' + #13#10 +
           '1. 打開瀏覽器去 https://go.microsoft.com/fwlink/p/?LinkId=2124703' + #13#10 +
           '2. 下載並安裝「Evergreen Bootstrapper」' + #13#10 +
           '3. 裝好之後重新開一次本程式就得',
           mbInformation, MB_OK);
  end;
end;
