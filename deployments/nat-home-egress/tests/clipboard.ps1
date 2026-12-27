# Windows CI only. Export a synthetic row via the real WPF context menu.
param([int]$AppId,[string]$ResultDir)
$ErrorActionPreference='Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $AppId -le 0) { throw 'CI fixture required' }
$client = Get-Process -Id $AppId
if (-not ($client.Path.StartsWith($env:RUNNER_TEMP + '\') -and $client.Name -eq 'v2rayN')) {
    throw 'Expected an isolated portable fixture'
}
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,PresentationCore,WindowsBase
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class WindowTest {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr w);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr w,int action);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr w,uint msg,IntPtr wp,IntPtr lp);
}
'@
$element = [System.Windows.Automation.AutomationElement]
$root = $element::RootElement
$tree = [System.Windows.Automation.TreeScope]::Descendants
$child = [System.Windows.Automation.TreeScope]::Children
function Find-ByProperty($parent,$key,$value,$scope=$tree) {
    $condition = [System.Windows.Automation.PropertyCondition]::new($key,$value)
    return $parent.FindFirst($scope,$condition)
}
function Get-AppWindows {
    $condition = [System.Windows.Automation.PropertyCondition]::new($element::ProcessIdProperty,[int]$AppId)
    $root.FindAll($child,$condition)
}
function Find-MenuEntry($name,$id) {
    for ($retry=0;$retry -lt 18;$retry++) {
        foreach ($w in @(Get-AppWindows)) {
            try {
                $target = Find-ByProperty $w $element::NameProperty $name
                if (!$target -and $id) { $target = Find-ByProperty $w $element::AutomationIdProperty $id }
                if ($target -and $target.Current.ProcessId -eq $AppId) { return $target }
            } catch [System.Windows.Automation.ElementNotAvailableException] {}
        }
        Start-Sleep -Milliseconds 120
    }
    return $null
}
function Find-Row($grid,$prefix) {
    $rows = $grid.FindAll($tree,[System.Windows.Automation.PropertyCondition]::new(
        $element::ControlTypeProperty,[System.Windows.Automation.ControlType]::DataItem))
    foreach ($row in $rows) {
        $cells=$row.FindAll($tree,[System.Windows.Automation.Condition]::TrueCondition)
        foreach ($cell in $cells) {
            if ($cell.Current.Name.StartsWith($prefix)) { return $row }
            $vp=$null
            if ($cell.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$vp) -and
                $vp.Current.Value.StartsWith($prefix)) { return $row }
        }
    }
    Write-Host "probe materialized row count $($rows.Count)"
    return $null
}
$grid=$null
for ($n=0;$n -lt 24 -and !$grid;$n++) {
    foreach ($w in @(Get-AppWindows)) {
        $grid = Find-ByProperty $w $element::AutomationIdProperty 'lstProfiles'
        if ($grid) { $main=$w; break }
    }
    if (!$grid) { Start-Sleep -Milliseconds 250 }
}
if (!$grid) {
    Write-Host "probe top-level window count $(@(Get-AppWindows).Count)"
    throw 'Profiles grid not visible'
}
$hwnd = [IntPtr]$main.Current.NativeWindowHandle
[void][WindowTest]::ShowWindow($hwnd,3)
[void][WindowTest]::SetForegroundWindow($hwnd)
Start-Sleep -Milliseconds 750
Write-Host 'probe located the official profiles grid'
foreach ($i in 1,3,5) {
    foreach ($kind in 'standard','internal') {
        $row=Find-Row $grid "Fixture$i "
        if (!$row) { throw 'Synthetic row not found' }
        $pattern = $row.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
        $pattern.Select()
        $cell = Find-ByProperty $row $element::ControlTypeProperty ([System.Windows.Automation.ControlType]::Custom)
        if ($cell -and $cell.Current.IsKeyboardFocusable) { $cell.SetFocus() } else { $grid.SetFocus() }
        Start-Sleep -Milliseconds 180
        if (!$pattern.Current.IsSelected) { throw 'Selection not confirmed' }
        [System.Windows.Clipboard]::Clear()
        [void][WindowTest]::PostMessage($hwnd,0x007b,$hwnd,[IntPtr](-1))
        $menu = Find-MenuEntry 'Export' ''
        if (!$menu) {
            Write-Host "probe menu window count $(@(Get-AppWindows).Count)"
            throw 'Export submenu not found'
        }
        $menu.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
        if ($kind -eq 'internal') {
            $action=Find-MenuEntry 'Export v2rayN Internal Share Link to Clipboard' 'menuExport2InnerUri'
        } else {
            $action=Find-MenuEntry 'Export Share Link to Clipboard' 'menuExport2ShareUrl'
        }
        if (!$action -or !$action.Current.IsEnabled) { throw 'Share action unavailable' }
        $action.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        for ($n=0;$n -lt 36 -and ![System.Windows.Clipboard]::ContainsText();$n++) {
            Start-Sleep -Milliseconds 100
        }
        $content=[System.Windows.Clipboard]::GetText()
        if (!$content.Trim() -or $content.Trim().Contains([char]10)) { throw 'Expected a single clipboard row' }
        [IO.File]::WriteAllText((Join-Path $ResultDir "$kind-$i.txt"),$content,[Text.UTF8Encoding]::new($false))
        [System.Windows.Clipboard]::Clear()
        Write-Host "probe copied fixture $i $kind via v2rayN menu"
    }
}
