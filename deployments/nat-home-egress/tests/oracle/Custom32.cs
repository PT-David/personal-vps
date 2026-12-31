// Reproduce the real 7.25.6 full Custom dispatch. No client/DB, subprocess or adapter.
using System.Reflection;
using System.Text.Json;
using ServiceLib;
using ServiceLib.Common;
using ServiceLib.Enums;
using ServiceLib.Handler;
using ServiceLib.Manager;
using ServiceLib.Models.Configs;
using ServiceLib.Models.CoreConfigs;
using ServiceLib.Models.Entities;

Environment.SetEnvironmentVariable(Global.LocalAppData, "0");
var work = new DirectoryInfo(Path.GetFullPath(args[0]));
var output = new List<object>();
var dest = Path.Combine(work.FullName, "delivered.json");
if (File.Exists(dest)) throw new InvalidOperationException("Not fresh");
foreach (var shape in new [] {"ordinary","native"})
{
    var path = Path.Combine(work.FullName, shape + ".json");
    var data = File.ReadAllBytes(path);
    using var payload = JsonDocument.Parse(data);
    var entries = payload.RootElement.GetProperty("inbounds").EnumerateArray().ToArray();
    int native = entries.Count(i => i.GetProperty("protocol").GetString() == "tun");
    int mixed = entries.Count(i => i.GetProperty("protocol").GetString() == "mixed");
    if (mixed != 2 || native != (shape == "native" ? 1 : 0)) throw new InvalidDataException();
    foreach (int? port in new int?[] {null, 0})
    {
        var item = new ProfileItem
        {
            IndexId = "fixture-" + shape,
            Address = path,
            ConfigType = EConfigType.Custom,
            CoreType = ECoreType.Xray,
            PreSocksPort = port
        };
        foreach (bool enabled in new [] {false,true,false})
        {
            var config = new Config();
            config.TunModeItem = new() {EnableTun = enabled, EnableLegacyProtect = false};
            typeof(AppManager).GetField("_config", BindingFlags.NonPublic | BindingFlags.Instance)!
                .SetValue(AppManager.Instance, config);
            var ctx = new CoreConfigContext
            {
                AppConfig = config, Node = item, RunCoreType = ECoreType.Xray,
                IsWindows = true, IsTunEnabled = enabled
            };
            if (ConfigHandler.GetPreSocksItem(config, item, ECoreType.Xray) != null)
                throw new InvalidOperationException("Unexpected front-end");
            var result = await CoreConfigHandler.GenerateClientConfig(ctx, dest);
            if (!result.Success || !data.SequenceEqual(File.ReadAllBytes(dest)) ||
                !data.SequenceEqual(File.ReadAllBytes(path)) || item.IndexId != "fixture-" + shape ||
                item.Address != path || item.PreSocksPort != port) throw new InvalidDataException();
            output.Add(new {shape, port, enabled, mixed, native, sameId=true, bytesEqual=true, front=false});
        }
    }
}
File.WriteAllText(args[1], JsonSerializer.Serialize(output, new JsonSerializerOptions { WriteIndented = true }));
