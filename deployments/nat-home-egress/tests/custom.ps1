# Windows CI only. Use the genuine Add a custom configuration dialog for one new file.
param([int]$AppId,[string]$ImportFile,[string]$Label)
$ErrorActionPreference='Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $AppId -le 0) { throw 'CI fixture required' }
$client=Get-Process -Id $AppId
$source=Get-Item -LiteralPath $ImportFile
$parent=Split-Path (Split-Path $client.Path)
if (-not ($client.Path.StartsWith($env:RUNNER_TEMP + '\') -and $client.Name -eq 'v2rayN' -and
    $source.FullName.StartsWith($parent + '\') -and $source.Directory.Name -eq 'import' -and
    $source.Name -match '^[0-9a-f]{32}\.json$' -and $Label.Length -lt 32)) {
    throw 'Expected an isolated portable fixture and its own generated file'
}
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,PresentationCore,WindowsBase
# UIA providers may block Invoke until their modal child closes. Keep the test driver
# available to resolve and operate that child by its process, control ID and type.
Add-Type -ReferencedAssemblies UIAutomationClient,UIAutomationTypes,WindowsBase -TypeDefinition @'
using System.Windows.Automation;
using System.Threading.Tasks;
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class FixturePicker {
    private delegate bool Visitor(IntPtr hwnd,IntPtr param);
    [DllImport("user32.dll")] private static extern bool EnumWindows(Visitor fn,IntPtr param);
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr root,Visitor fn,IntPtr param);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd,out int pid);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern int GetClassName(IntPtr hwnd,StringBuilder buf,int n);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,EntryPoint="SendMessageTimeoutW")] private static extern IntPtr ReadText(IntPtr hwnd,uint msg,IntPtr wparam,StringBuilder buf,uint flags,uint ms,out IntPtr result);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern IntPtr SendMessageTimeout(IntPtr hwnd,uint msg,IntPtr wparam,string text,uint flags,uint ms,out IntPtr result);
    [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr hwnd,uint msg,IntPtr wparam,IntPtr lparam);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern int GetDlgCtrlID(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern IntPtr GetParent(IntPtr hwnd);
    private static string ClassOf(IntPtr h) {
        var s=new StringBuilder(120);
        GetClassName(h,s,120);
        return s.ToString();
    }
    private static bool Valid(int pid,IntPtr h) {
        int who;
        GetWindowThreadProcessId(h,out who);
        return who==pid && IsWindowVisible(h) && IsWindowEnabled(h);
    }
    public static string Choose(int pid,string path) {
        var trace=new List<string>();
        var candidates=new List<IntPtr>();
        EnumWindows((win,unused)=>{
            if (Valid(pid,win) && ClassOf(win)=="#32770") candidates.Add(win);
            return true;
        },IntPtr.Zero);
        if (candidates.Count!=1) return "native dialog count "+candidates.Count;
        var dlg=candidates[0];
        var fields=new List<IntPtr>();
        var buttons=new List<IntPtr>();
        EnumChildWindows(dlg,(h,unused)=>{
            if (!Valid(pid,h)) return true;
            var cls=ClassOf(h);
            int id=GetDlgCtrlID(h);
            var parent=GetParent(h);
            if (cls=="Button" || cls=="Edit" || cls.StartsWith("ComboBox"))
                trace.Add(cls+":"+id+"/"+GetDlgCtrlID(parent));
            if (cls=="Button" && id==1) buttons.Add(h);
            if (cls=="Edit" && (id==1001 || id==1148 || GetDlgCtrlID(parent)==1148 ||
                GetDlgCtrlID(GetParent(parent))==1148)) fields.Add(h);
            return true;
        },IntPtr.Zero);
        if (fields.Count!=1 || buttons.Count!=1) return "controls "+String.Join(",",trace);
        var text=new StringBuilder(120);
        IntPtr result;
        ReadText(buttons[0],13,(IntPtr)text.Capacity,text,2,2000,out result);
        if (!text.ToString().Replace("&","").Equals("Open",StringComparison.OrdinalIgnoreCase)) return "not Open";
        if (!Valid(pid,fields[0]) || !Valid(pid,buttons[0])) return "not active";
        if (SendMessageTimeout(fields[0],12,IntPtr.Zero,path,2,2000,out result)==IntPtr.Zero ||
             result==IntPtr.Zero) throw new Exception("Native file input unavailable");
        var value=new StringBuilder(path.Length+16);
        ReadText(fields[0],13,(IntPtr)value.Capacity,value,2,2000,out result);
        if (value.ToString()!=path)
            throw new Exception("Native file input changed");
        if (!PostMessage(buttons[0],0xF5,IntPtr.Zero,IntPtr.Zero)) throw new Exception("Native Open failed");
        return "confirmed";
    }
}
public static class ModalAction {
    public static Task Open(InvokePattern verified) {
        return Task.Run(() => verified.Invoke());
    }
}
'@
$element=[System.Windows.Automation.AutomationElement]
$types=[System.Windows.Automation.ControlType]
$tree=[System.Windows.Automation.TreeScope]::Descendants
$child=[System.Windows.Automation.TreeScope]::Children
$own=[System.Windows.Automation.PropertyCondition]::new($element::ProcessIdProperty,[int]$AppId)
$desktop=$element::RootElement
$expand=[System.Windows.Automation.ExpandCollapsePattern]::Pattern
$value=[System.Windows.Automation.ValuePattern]::Pattern
$invoke=[System.Windows.Automation.InvokePattern]::Pattern
function Get-FixtureControl($id,$name,$type,[int]$retries=18) {
    $key=$element::AutomationIdProperty
    if (!$id) { $key=$element::NameProperty; $id=$name }
    $cond=[System.Windows.Automation.AndCondition]::new(
        [System.Windows.Automation.PropertyCondition]::new($key,$id),
        [System.Windows.Automation.PropertyCondition]::new($element::ControlTypeProperty,$type))
    for ($n=0;$n -lt $retries;$n++) {
        foreach ($w in $desktop.FindAll($child,$own)) {
            try {
                $target=$w.FindFirst($tree,$cond)
                if ($target -and $target.Current.ProcessId -eq $AppId -and $target.Current.IsEnabled -and
                    !$target.Current.IsOffscreen) { return $target }
            } catch [System.Windows.Automation.ElementNotAvailableException] {}
        }
        Start-Sleep -Milliseconds 100
    }
    return $null
}
function Get-RequiredControl($id,$name,$type) {
    $item=Get-FixtureControl $id $name $type
    if (!$item) { Write-Host "probe import: unavailable control $id"; throw 'Expected UI element not visible' }
    return $item
}
Write-Host 'probe import: configuration menu'
$menu=Get-RequiredControl '' 'Configuration' $types::MenuItem
$menu.GetCurrentPattern($expand).Expand()
$add=Get-RequiredControl 'menuAddCustomServer' '' $types::MenuItem
$menuJob=[ModalAction]::Open($add.GetCurrentPattern($invoke))
Write-Host 'probe import: native browse'
$browse=Get-RequiredControl 'btnBrowse' '' $types::Button
$browseJob=[ModalAction]::Open($browse.GetCurrentPattern($invoke))
Write-Host 'probe import: choose generated file'
# The common file picker uses native Win32 controls. Bind only the verified process' unique
# dialog with a matching file name edit and IDOK button. No global key or focus fallback.
for ($n=0;$n -lt 48;$n++) {
    try { $state=[FixturePicker]::Choose($AppId,$source.FullName) }
    catch {
        $cause=$_.Exception.GetBaseException()
        $code=$cause.GetType().Name
        if ($cause.Message -in @('Native file input unavailable','Native file input changed','Native Open failed')) { $code=$cause.Message }
        Write-Host "probe import: native picker failed at $code"
        throw 'Failed to operate the verified native picker'
    }
    if ($state -eq 'confirmed') { break }
    Start-Sleep -Milliseconds 120
}
if ($state -ne 'confirmed') {
    Write-Host "probe import: native picker $state"
    throw 'No unique native picker'
}
Write-Host 'probe import: verified native file name control'
Write-Host 'probe import: verify copied GUID and Xray selection'
for ($n=0;$n -lt 15;$n++) {
    $addr=Get-FixtureControl 'txtAddress' '' $types::Edit 3
    if ($addr -and $addr.GetCurrentPattern($value).Current.Value -match '^[a-f0-9-]{36}\.json$') { break }
    Start-Sleep -Milliseconds 100
}
if ($n -ge 15) { throw 'Copy not confirmed' }
# The GUID may already exist at browse time. Require the browse command to finish
# and the editor to be usable before choosing its final fields.
$browse=Get-RequiredControl 'btnBrowse' '' $types::Button
$core=Get-RequiredControl 'cmbCoreType' '' $types::ComboBox
$select=[System.Windows.Automation.SelectionPattern]::Pattern
$selected=$core.GetCurrentPattern($select).Current.GetSelection()
if ($selected.Count -ne 1 -or $selected[0].Current.Name -ne 'Xray') {
    $core.GetCurrentPattern($expand).Expand()
    $xray=Get-RequiredControl '' 'Xray' $types::ListItem
    $xray.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
    $core.GetCurrentPattern($expand).Collapse()
}
$socks=Get-RequiredControl 'txtPreSocksPort' '' $types::Edit
if ($socks.GetCurrentPattern($value).Current.Value -notin @('','0')) { throw 'Unexpected front proxy' }
$alias=Get-RequiredControl 'txtRemarks' '' $types::Edit
$alias.SetFocus()
$alias.GetCurrentPattern($value).SetValue($Label)
if ($alias.GetCurrentPattern($value).Current.Value -ne $Label) { throw 'Remark mismatch' }
$save=Get-RequiredControl 'btnSave' '' $types::Button
$save.SetFocus()
$finalCore=$core.GetCurrentPattern($select).Current.GetSelection()
if ($finalCore.Count -ne 1 -or $finalCore[0].Current.Name -ne 'Xray' -or
    $alias.GetCurrentPattern($value).Current.Value -ne $Label) { throw 'Final fields mismatch' }
$saveJob=[ModalAction]::Open($save.GetCurrentPattern($invoke))
for ($n=0;$n -lt 45;$n++) {
    Start-Sleep -Milliseconds 120
    if ($saveJob.IsFaulted) { throw 'Save command failed' }
    # A disabled Save during EditCustomServer is not evidence of a closed dialog.
    if ($saveJob.IsCompleted -and (Get-FixtureControl '' 'Configuration' $types::MenuItem 1) -and
        !(Get-FixtureControl 'btnSave' '' $types::Button 1)) {
        Write-Host 'probe import: editor closed, checking committed copy'
        exit 0
    }
}
throw 'Save not confirmed'
