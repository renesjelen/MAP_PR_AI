using Microsoft.AspNetCore.Builder;
class Program {
    public static void Main(string[] args) {
        var app = WebApplication.CreateBuilder(args).Build();
        app.MapGet("/order", Order);
        app.Run();
    }
    static string Order() { return Format(42); }
    static string Format(int id) { return id.ToString(); }
    static string Format(string id) { return id; }
}
