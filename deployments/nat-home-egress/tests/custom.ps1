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
$edit=$null
$open=$null
for ($n=0;$n -lt 24 -and !$edit;$n++) {
    foreach ($w in $desktop.FindAll($child,$own)) {
        $dialogs=@($w)+@($w.FindAll($tree,[System.Windows.Automation.PropertyCondition]::new(
            $element::ClassNameProperty,'#32770')))
        foreach ($dlg in $dialogs) {
            if ($dlg.Current.ClassName -ne '#32770' -or $dlg.Current.ProcessId -ne $AppId) { continue }
            $controls=$dlg.FindAll($tree,[System.Windows.Automation.Condition]::TrueCondition)
            foreach ($c in $controls) {
                if ($c.Current.ProcessId -ne $AppId -or !$c.Current.IsEnabled -or $c.Current.IsOffscreen) { continue }
                $id=$c.Current.AutomationId
                if ($c.Current.ControlType -eq $types::Button -and $id -eq '1') { $open=$c }
                if ($c.Current.ControlType -ne $types::Edit) { continue }
                $owner=[System.Windows.Automation.TreeWalker]::RawViewWalker.GetParent($c)
                if ($id -in @('1001','1148') -or $owner.Current.AutomationId -in @('1148','FileNameControlHost') -or
                    $c.Current.Name -in @('File name:', 'File name')) { $edit=$c }
            }
        }
    }
    if (!$edit) { Start-Sleep -Milliseconds 140 }
}
if (!$edit -or !$open) {
    Write-Host "probe import: browse provider $($browseJob.Status), edit $([bool]$edit), button $([bool]$open)"
    foreach ($w in $desktop.FindAll($child,$own)) {
        $ids=@()
        foreach ($c in $w.FindAll($tree,[System.Windows.Automation.Condition]::TrueCondition)) {
            if ($c.Current.ControlType -in @($types::Edit,$types::ComboBox,$types::Window) -and
                $c.Current.AutomationId -match '^[a-zA-Z0-9_]{1,32}
$edit.GetCurrentPattern($value).SetValue($source.FullName)
if ($edit.GetCurrentPattern($value).Current.Value -ne $source.FullName) { throw 'File selection mismatch' }
$openJob=[ModalAction]::Open($open.GetCurrentPattern($invoke))
Write-Host 'probe import: verify copied GUID and Xray selection'
for ($n=0;$n -lt 15;$n++) {
    $addr=Get-FixtureControl 'txtAddress' '' $types::Edit 3
    if ($addr -and $addr.GetCurrentPattern($value).Current.Value -match '^[a-f0-9-]{36}\.json$') { break }
    Start-Sleep -Milliseconds 100
}
if ($n -ge 15) { throw 'Copy not confirmed' }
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
$alias.GetCurrentPattern($value).SetValue($Label)
if ($alias.GetCurrentPattern($value).Current.Value -ne $Label) { throw 'Remark mismatch' }
$save=Get-RequiredControl 'btnSave' '' $types::Button
$saveJob=[ModalAction]::Open($save.GetCurrentPattern($invoke))
for ($n=0;$n -lt 45;$n++) {
    Start-Sleep -Milliseconds 120
    if (!(Get-FixtureControl 'btnSave' '' $types::Button 1)) {
        Write-Host 'probe import: saved with v2rayN 7.25.6'
        exit 0
    }
}
throw 'Save not confirmed'
) { $ids+=$c.Current.AutomationId }
        }
        Write-Host "probe import: fixture controls $($ids -join ',')"
    }
    throw 'Open dialog file controls not resolved'
}
Write-Host 'probe import: verified native file name control'
$edit.GetCurrentPattern($value).SetValue($source.FullName)
if ($edit.GetCurrentPattern($value).Current.Value -ne $source.FullName) { throw 'File selection mismatch' }
$open=Get-RequiredControl '1' '' $types::Button
$openJob=[ModalAction]::Open($open.GetCurrentPattern($invoke))
Write-Host 'probe import: verify copied GUID and Xray selection'
for ($n=0;$n -lt 55;$n++) {
    $addr=Get-FixtureControl 'txtAddress' '' $types::Edit 3
    if ($addr -and $addr.GetCurrentPattern($value).Current.Value -match '^[a-f0-9-]{36}\.json$') { break }
    Start-Sleep -Milliseconds 100
}
if ($n -ge 55) { throw 'Copy not confirmed' }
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
$alias.GetCurrentPattern($value).SetValue($Label)
if ($alias.GetCurrentPattern($value).Current.Value -ne $Label) { throw 'Remark mismatch' }
$save=Get-RequiredControl 'btnSave' '' $types::Button
$saveJob=[ModalAction]::Open($save.GetCurrentPattern($invoke))
for ($n=0;$n -lt 45;$n++) {
    Start-Sleep -Milliseconds 120
    if (!(Get-FixtureControl 'btnSave' '' $types::Button 1)) {
        Write-Host 'probe import: saved with v2rayN 7.25.6'
        exit 0
    }
}
throw 'Save not confirmed'
