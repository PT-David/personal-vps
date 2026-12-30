// Test only. No App.Init, elevation, adapters, connections, listeners or client data.
using System.Reflection;
using System.Text.Json;
using ServiceLib;
using ServiceLib.Common;
using ServiceLib.Enums;
using ServiceLib.Manager;
using ServiceLib.Models.Configs;
using ServiceLib.Models.CoreConfigs;
using ServiceLib.Models.Entities;
using ServiceLib.Services.CoreConfig;

const BindingFlags Hidden = BindingFlags.NonPublic | BindingFlags.Instance;
var dir = new DirectoryInfo(AppContext.BaseDirectory);
Environment.SetEnvironmentVariable(Global.LocalAppData, "0");
var child = Utils.GetBinPath(Utils.GetExeName("sing-box"), "sing_box");
if (!Path.GetFullPath(child).StartsWith(dir.FullName, StringComparison.OrdinalIgnoreCase) ||
    File.Exists(child)) throw new InvalidOperationException("Require an empty scratch build");
using var inputs = JsonDocument.Parse(File.ReadAllText(args[0]));
var results = new List<object>();
try
{
    foreach (var row in inputs.RootElement.EnumerateArray())
    {
        if (row.GetProperty("companion").GetBoolean()) File.WriteAllBytes(child, []);
        else File.Delete(child);
        var config = JsonUtils.Deserialize<Config>(row.GetProperty("config").GetRawText())!;
        typeof(AppManager).GetField("_config", Hidden)!.SetValue(AppManager.Instance, config);
        var ctx = new CoreConfigContext
        {
            AppConfig = config,
            Node = new ProfileItem { Address = "synthetic.invalid", Port = 443 },
            RunCoreType = ECoreType.Xray,
            IsWindows = true,
            IsTunEnabled = config.TunModeItem.EnableTun,
            HasGlobalIPv6Address = row.GetProperty("globalV6").GetBoolean(),
            ProtectCoreTypeList = [ECoreType.Xray, ECoreType.sing_box]
        };
        var generator = new CoreConfigV2rayService(ctx);
        var service = generator.GetType();
        var client = JsonUtils.Deserialize<V2rayConfig>(EmbedUtils.GetEmbedText(Global.V2raySampleClient))!;
        service.GetField("_coreConfig", Hidden)!.SetValue(generator, client);
        foreach (var method in new[] { "GenInbounds", "GenRouting" })
            service.GetMethod(method, Hidden)!.Invoke(generator, null);
        if (client.inbounds.Count == 0 || (ctx.IsTunEnabled &&
            (client.inbounds.Last().tag != "tun" || client.routing.rules.Count < 5)))
            throw new InvalidOperationException("Missing native inbounds or guards");
        results.Add(new {client.inbounds, rules = client.routing.rules.Take(5)});
    }
    File.WriteAllText(args[1], JsonUtils.Serialize(results));
}
finally
{
    File.Delete(child);
}
