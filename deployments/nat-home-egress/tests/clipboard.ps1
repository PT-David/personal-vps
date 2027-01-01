# Windows CI only. Use the official WPF context menu in a new synthetic portable instance.
param([int]$AppId,[string]$ResultDir,[string]$Activate,[switch]$SaveSyntheticHy2,[ValidateSet('Reload','TrayExit')][string]$Operation)
$ErrorActionPreference='Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $AppId -le 0) { throw 'CI fixture required' }
if ($SaveSyntheticHy2 -and $Activate -cne 'A3 HY2 inherited') { throw 'Expected the exact issue 22 fixture' }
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
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint x,uint y,uint data,UIntPtr extra);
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
if ($Operation -eq 'Reload') {
    $cmd = Find-MenuEntry 'Reload' 'menuReload'
    if (!$cmd -or $cmd.Current.AutomationId -ne 'menuReload' -or !$cmd.Current.IsEnabled) {
        throw 'Reload not available'
    }
    $cmd.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    return
}
if ($Operation -eq 'TrayExit') {
    # Window Close only hides this WPF version. Invoke Exit only on this portable instance.
    if (!$Activate -or !$Activate.EndsWith(' HY2') -or $Activate.Length -lt 7) {throw 'Unexpected fixture'}
    $tray = Find-ByProperty $root $element::ClassNameProperty 'Shell_TrayWnd' $child
    if (!$tray) {exit 3}
    $buttonCondition = [System.Windows.Automation.PropertyCondition]::new(
        $element::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
    $matches = @($tray.FindAll($tree, $buttonCondition) | Where-Object {
        $_.Current.Name.Contains($Activate) -and !$_.Current.IsOffscreen })
    if (!$matches.Count) {
        $more = Find-ByProperty $tray $element::NameProperty 'Show hidden icons'
        if ($more -and $more.Current.IsEnabled) {
            $more.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            Start-Sleep -Milliseconds 500
            $overflow = Find-ByProperty $root $element::ClassNameProperty 'NotifyIconOverflowWindow' $child
            if ($overflow) {
                $matches = @($overflow.FindAll($tree, $buttonCondition) | Where-Object {
                    $_.Current.Name.Contains($Activate) -and !$_.Current.IsOffscreen })
            }
        }
    }
    if ($matches.Count -ne 1) {exit 3}
    $rect = $matches[0].Current.BoundingRectangle
    $x = [int]($rect.X + $rect.Width / 2)
    $y = [int]($rect.Y + $rect.Height / 2)
    [void][WindowTest]::SetCursorPos($x,$y)
    $at = $element::FromPoint([System.Windows.Point]::new($x,$y))
    if (!$at.Current.Name.Contains($Activate)) {exit 3}
    [WindowTest]::mouse_event(8,0,0,0,[UIntPtr]::Zero)
    [WindowTest]::mouse_event(16,0,0,0,[UIntPtr]::Zero)
    $exit = Find-MenuEntry 'Exit' 'menuExit'
    if (!$exit -or $exit.Current.AutomationId -ne 'menuExit' -or !$exit.Current.IsEnabled) {exit 3}
    $exit.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    if (!$client.WaitForExit(15000)) {throw 'Exit not confirmed'}
    return
}
$indices = @(1,3,5)
$kinds = @('standard','internal')
if ($Activate) {
    if ($Activate.Length -lt 7 -or $Activate.Length -gt 32) { throw 'Invalid fixture name' }
    $indices = @(0)
    $kinds = @('activate')
}
foreach ($i in $indices) {
    foreach ($kind in $kinds) {
        $prefix = if ($Activate) { $Activate } else { "A$i " }
        $row=Find-Row $grid $prefix
        if (!$row) { throw 'Synthetic row not found' }
        $pattern = $row.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
        $pattern.Select()
        $cell = Find-ByProperty $row $element::ControlTypeProperty ([System.Windows.Automation.ControlType]::Custom)
        if ($cell -and $cell.Current.IsKeyboardFocusable) { $cell.SetFocus() } else { $grid.SetFocus() }
        Start-Sleep -Milliseconds 180
        if (!$pattern.Current.IsSelected) { throw 'Selection not confirmed' }
        if ($SaveSyntheticHy2) {
            $menuName='Edit server'
            $menuId='menuEditServer'
        } elseif ($Activate) {
            $menuName='Set as active'
            $menuId='menuSetDefaultServer'
        } else {
            [System.Windows.Clipboard]::Clear()
            $menuName='Export'
            $menuId=''
        }
        # Use the WPF keyboard context command only on the selected grid.
        [void][WindowTest]::PostMessage($hwnd,0x100,[IntPtr]0x5d,[IntPtr]1)
        [void][WindowTest]::PostMessage($hwnd,0x101,[IntPtr]0x5d,[IntPtr](-1073741823))
        $menu = Find-MenuEntry $menuName $menuId
        if (!$menu) {
            $rect=$row.Current.BoundingRectangle
            $x=[int]($rect.X+80)
            $y=[int]($rect.Y+$rect.Height/2)
            [void][WindowTest]::SetCursorPos($x,$y)
            Start-Sleep -Milliseconds 150
            $at=$element::FromPoint([System.Windows.Point]::new($x,$y))
            $match=$false
            while ($at -and $at.Current.ProcessId -eq $AppId) {
                if ($element::Compare($at,$row)) { $match=$true; break }
                $at=[System.Windows.Automation.TreeWalker]::RawViewWalker.GetParent($at)
            }
            if (!$match) { throw 'The selected fixture row is not under the cursor' }
            [WindowTest]::mouse_event(8,0,0,0,[UIntPtr]::Zero)
            [WindowTest]::mouse_event(16,0,0,0,[UIntPtr]::Zero)
            $menu = Find-MenuEntry $menuName $menuId
        }
        if (!$menu) {
            Write-Host "probe menu window count $(@(Get-AppWindows).Count)"
            foreach ($w in @(Get-AppWindows)) {
                $entries = $w.FindAll($tree,[System.Windows.Automation.PropertyCondition]::new(
                    $element::ControlTypeProperty,[System.Windows.Automation.ControlType]::MenuItem))
                Write-Host "probe menu entries $($entries.Count)"
            }
            throw 'Fixture context menu not found'
        }
        if ($SaveSyntheticHy2) {
            if (!$menu.Current.IsEnabled -or !$pattern.Current.IsSelected -or
                $menu.Current.AutomationId -ne 'menuEditServer') { throw 'Synthetic edit command unavailable' }
            $menu.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            $field=Find-MenuEntry 'Issue 22 test label' 'txtRemarks'
            $save=Find-MenuEntry 'Issue 22 test save' 'btnSave'
            if (!$field -or !$save -or !$save.Current.IsEnabled) { throw 'Synthetic editor unavailable' }
            $remarks=$field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if ($remarks.Current.Value -cne 'A3 HY2 inherited') { throw 'Unexpected profile' }
            $remarks.SetValue('A3 HY2 saved')
            $save.SetFocus()
            if ($remarks.Current.Value -cne 'A3 HY2 saved') { throw 'Fixture edit failed' }
            $save.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            Write-Host 'probe saved the isolated fixed HY2 with the official editor'
            return
        }
        if ($Activate) {
            if (!$menu.Current.IsEnabled -or !$pattern.Current.IsSelected -or
                $menu.Current.AutomationId -ne 'menuSetDefaultServer') { throw 'Active command unavailable' }
            $menu.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            Write-Host 'probe activated one fixture via the official context menu'
            return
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
