using System.Net;
using System.Net.Sockets;

namespace PythonManager;

internal static class ProjectStartup
{
    internal static bool IsExpectedFlaskStartup(string line, Uri expectedUrl)
    {
        const string marker = "Running on ";
        int markerIndex = line.IndexOf(marker, StringComparison.OrdinalIgnoreCase);
        if (markerIndex < 0)
        {
            return false;
        }

        string address = line[(markerIndex + marker.Length)..];
        int end = address.IndexOfAny([' ', '\t', '\r', '\n', '\u001b']);
        if (end >= 0)
        {
            address = address[..end];
        }

        return Uri.TryCreate(address, UriKind.Absolute, out var actualUrl)
            && string.Equals(actualUrl.Scheme, expectedUrl.Scheme, StringComparison.OrdinalIgnoreCase)
            && string.Equals(actualUrl.Host, expectedUrl.Host, StringComparison.OrdinalIgnoreCase)
            && actualUrl.Port == expectedUrl.Port;
    }

    internal static bool IsPortAvailable(Uri url, out string? error)
    {
        error = null;
        IPAddress address = IPAddress.TryParse(url.DnsSafeHost, out var parsed)
            ? parsed
            : IPAddress.Loopback;
        var listener = new TcpListener(address, url.Port);
        try
        {
            listener.Server.ExclusiveAddressUse = true;
            listener.Start();
            return true;
        }
        catch (SocketException ex)
        {
            error = ex.Message;
            return false;
        }
        finally
        {
            listener.Stop();
        }
    }
}
