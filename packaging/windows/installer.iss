; Instalador Inno Setup de DevHub (Windows 10/11).
; Compilar en Windows con Inno Setup 6 instalado:
;   iscc packaging\windows\installer.iss
; Salida: dist-installer\DevHub-Setup-<version>.exe
;
; Datos personales: %APPDATA%\DevHub y %LOCALAPPDATA%\DevHub, creados en
; runtime. El instalador NUNCA escribe ni borra datos; la desinstalación
; los conserva por defecto (pregunta de confirmación al desinstalar).

#define MyAppName "DevHub"
#define MyAppExeName "devhub.exe"
#define MyAppVersion GetEnv("DEVHUB_VERSION")
#if MyAppVersion == ""
  #define MyAppVersion "0.0.0-dev"
#endif
#define MyAppPublisher "DevHub"
#define BuildDir "..\\..\\dist\\devhub"

[Setup]
; GUID hex válido (el anterior contenía caracteres no hex: corregido
; antes de dar el instalador por estable, cambiarlo después rompería
; la ruta de actualización de quien lo hubiera instalado).
AppId={{3F2A1B0C-1DE7-4B11-8000-00C0DE000001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=..\..\dist-installer
OutputBaseFilename=DevHub-Setup-{#MyAppVersion}
SetupIconFile=..\..\assets\devhub.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
; Licencias mostradas por el asistente (MIT propia + avisos de terceros
; incluidos como ficheros en {app}\LICENSE, THIRD-PARTY-NOTICES.md,
; licenses\ y docs\BUILDING.md). [Files] copia todo dist\devhub tal cual,
; incluida la subcarpeta _internal\ de PyInstaller 6.
; Formato onedir a propósito: las DLL de Qt/PySide6 quedan como ficheros
; separados para permitir su sustitución (LGPL §4(d)(1)). No usar onefile.
LicenseFile=..\..\LICENSE
Compression=lzma2/max
SolidCompression=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
; La desinstalación NO toca %APPDATA%\DevHub ni %LOCALAPPDATA%\DevHub.
; Ver [Code] CurUninstallStepChanged: borrado solo si el usuario lo marca.

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el escritorio"; GroupDescription: "Accesos directos:"; Flags: unchecked
Name: "autostart"; Description: "Iniciar DevHub con Windows (solo este usuario)"; GroupDescription: "Inicio automático:"; Flags: unchecked

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; Autostart opcional HKCU (sin admin). Rutas con espacios entre comillas.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DevHub"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Iniciar DevHub ahora"; Flags: nowait postinstall skipifsilent

[Code]
// Borrado opcional de datos personales: Inno no permite añadir páginas
// al wizard del desinstalador (no existe wpUninstall) y una página creada
// en InitializeWizard (wizard del instalador) jamás aparecería al
// desinstalar. Patrón soportado: preguntar con MsgBox al terminar la
// desinstalación; por defecto NO se responde que sí (MB_DEFBUTTON2), así
// que ante cualquier cierre accidental se conservan los datos.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultId: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    ResultId := MsgBox(
      '¿Eliminar también los datos personales de DevHub?' #13#10#13#10 +
      'Por defecto se conservan configuración, bóveda, tareas e historial' #13#10 +
      '(%APPDATA%\DevHub y %LOCALAPPDATA%\DevHub).',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2);
    if ResultId = IDYES then
    begin
      DelTree(ExpandConstant('{userappdata}\DevHub'), True, True, True);
      DelTree(ExpandConstant('{userlocalappdata}\DevHub'), True, True, True);
    end;
  end;
end;
