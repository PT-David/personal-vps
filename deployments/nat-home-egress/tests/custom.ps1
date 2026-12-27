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
function Get-FixtureControl($id,$name,$type,[int]$retries=45) {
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
    if (!$item) { throw 'Expected UI element not visible' }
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
$edit=Get-RequiredControl '1001' '' $types::Edit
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
