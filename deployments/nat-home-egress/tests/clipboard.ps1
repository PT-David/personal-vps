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
    // The tested WPF version uses H.NotifyIcon.Wpf v2.4.1's default process-path GUID.
    // See HavenDV/H.NotifyIcon v2.4.1, src/libs/H.NotifyIcon/Core/TrayIcon.cs.
    [StructLayout(LayoutKind.Sequential)] struct IconId {
        public uint size;
        public IntPtr window;
        public uint id;
        public Guid guid;
    }
    [StructLayout(LayoutKind.Sequential)] struct Rect {
        public int left, top, right, bottom;
    }
    [DllImport("shell32.dll")] static extern int Shell_NotifyIconGetRect(ref IconId id, out Rect rect);
    public static int IconCenter(string exe, out int x, out int y) {
        byte[] digest;
        using (var sha = System.Security.Cryptography.SHA256.Create()) {
            digest = sha.ComputeHash(System.Text.Encoding.UTF8.GetBytes(exe + "_"));
        }
        Array.Resize(ref digest, 16);
        IconId id = new IconId { size = (uint)Marshal.SizeOf(typeof(IconId)), guid = new Guid(digest) };
        Rect rect;
        x = y = 0;
        int status = Shell_NotifyIconGetRect(ref id, out rect);
        if (status != 0) return status;
        if (rect.right <= rect.left || rect.bottom <= rect.top) return -1;
        x = (rect.left + rect.right) / 2;
        y = (rect.top + rect.bottom) / 2;
        return 0;
    }
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr w);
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
    function Test-OurIcon($item) {
        # The stock tray peer may expose the tooltip via either Name or HelpText.
        if (!$item -or $item.Current.IsOffscreen) {return $false}
        $text = $item.Current.Name + ' ' + $item.Current.HelpText
        return $text.Contains($Activate)
    }
    function Find-OurIcon($area) {
        if (!$area) {return}
        $area.FindAll($tree, [System.Windows.Automation.Condition]::TrueCondition) | Where-Object {
            (Test-OurIcon $_) -and $_.Current.BoundingRectangle.Width -gt 0 -and
            $_.Current.BoundingRectangle.Height -gt 0
        }
    }
    $notify = Find-ByProperty $tray $element::ClassNameProperty 'TrayNotifyWnd'
    if (!$notify) {$notify = $tray}
    $icons = @(Find-OurIcon $notify)
    $more = $null
    $overflow = $null
    if (!$icons.Count) {
        $more = Find-ByProperty $notify $element::NameProperty 'Show hidden icons'
        if (!$more) {$more = Find-ByProperty $notify $element::AutomationIdProperty '1502'}
        # Explorer may expose this transient tool window by HWND only. Require a
        # visible overflow on this shell, never an unrelated Explorer window.
        function Find-Overflow {
            $win = [WindowTest]::FindWindow('NotifyIconOverflowWindow',$null)
            if ($win -ne [IntPtr]::Zero -and [WindowTest]::IsWindowVisible($win)) {
                $peer = $element::FromHandle($win)
                if ($peer.Current.ProcessId -eq $tray.Current.ProcessId) {return $peer}
            }
        }
        $overflow = Find-Overflow
        $step = 0
        if (!$overflow -and $more -and $more.Current.IsEnabled -and
            ($more.Current.Name -match '^Show hidden icons' -or
             ($more.Current.AutomationId -eq '1502' -and $more.Current.ClassName -eq 'Button'))) {
            $step = 1
            # On Server 2022 the chevron is a toggle button, not always an Invoke peer.
            $pattern = $null
            if ($more.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$pattern)) {
                if ($pattern.Current.ExpandCollapseState -eq [System.Windows.Automation.ExpandCollapseState]::Collapsed) {
                    $pattern.Expand()
                }
            } elseif ($more.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$pattern)) {
                if ($pattern.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::Off) {
                    $pattern.Toggle()
                }
            } elseif ($more.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$pattern)) {
                $pattern.Invoke()
            } elseif ($more.Current.NativeWindowHandle -and $more.Current.ClassName -eq 'Button' -and
                      $more.Current.ProcessId -eq $tray.Current.ProcessId -and $more.Current.AutomationId -eq '1502') {
                # BM_CLICK on Explorer's identified notification chevron only.
                [void][WindowTest]::PostMessage([IntPtr]$more.Current.NativeWindowHandle,0xF5,[IntPtr]::Zero,[IntPtr]::Zero)
            }
            Start-Sleep -Milliseconds 600
            $overflow = Find-Overflow
            if (!$overflow -and !$more.Current.IsOffscreen) {
                $box = $more.Current.BoundingRectangle
                $px = [int]($box.X + $box.Width / 2)
                $py = [int]($box.Y + $box.Height / 2)
                $hover = $element::FromPoint([System.Windows.Point]::new($px,$py))
                if ($hover -and $more.Equals($hover) -and [WindowTest]::SetCursorPos($px,$py)) {
                    $step = 2
                    [WindowTest]::mouse_event(2,0,0,0,[UIntPtr]::Zero)
                    [WindowTest]::mouse_event(4,0,0,0,[UIntPtr]::Zero)
                    Start-Sleep -Milliseconds 600
                    $overflow = Find-Overflow
                }
            }
        }
        if (!$overflow) {
            $overflow = Find-ByProperty $root $element::ClassNameProperty 'NotifyIconOverflowWindow' $child
        }
        $icons = @(Find-OurIcon $overflow)
    }
    # Some Explorer toolbars omit the per-icon accessible text. Ask the shell for
    # this exact test executable's icon instead. A hidden icon or a changed point is not a match.
    $x = 0
    $y = 0
    $shellStatus = [WindowTest]::IconCenter($client.Path, [ref]$x, [ref]$y)
    if ($shellStatus -ne 0) {
        if ($icons.Count -ne 1) {
            Write-Host "tray-state $([int]$step) $([int][bool]$overflow) $($icons.Count) $shellStatus"
            exit 4
        }
        $rect = $icons[0].Current.BoundingRectangle
        $x = [int]($rect.X + $rect.Width / 2)
        $y = [int]($rect.Y + $rect.Height / 2)
    }
    if (![WindowTest]::SetCursorPos($x,$y)) {exit 5}
    $at = $element::FromPoint([System.Windows.Point]::new($x,$y))
    if (!$at -or $at.Current.ProcessId -ne $tray.Current.ProcessId -or $client.HasExited) {exit 5}
    if ($shellStatus -eq 0) {
        $nextX = 0
        $nextY = 0
        if ([WindowTest]::IconCenter($client.Path,[ref]$nextX,[ref]$nextY) -ne 0 -or
            $nextX -ne $x -or $nextY -ne $y) {exit 5}
    } elseif (!(Test-OurIcon $at)) {exit 5}
    [WindowTest]::mouse_event(8,0,0,0,[UIntPtr]::Zero)
    [WindowTest]::mouse_event(16,0,0,0,[UIntPtr]::Zero)
    $exit = Find-MenuEntry 'Exit' 'menuExit'
    if (!$exit -or $exit.Current.AutomationId -ne 'menuExit' -or !$exit.Current.IsEnabled) {exit 6}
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
