// VEGAS Pro Skript: legt alle Overlays aus platzierung.csv auf eigene Spuren.
// Benutzung: Cursor an den Anfang der Folge setzen (dort, wo das Video bei 0:00 beginnt),
// dann Extras > Skripterstellung > Skript ausführen... > diese Datei wählen > platzierung.csv auswählen.
using System;
using System.IO;
using System.Globalization;
using System.Collections.Generic;
using System.Windows.Forms;
using ScriptPortal.Vegas;

public class EntryPoint
{
    public void FromVegas(Vegas vegas)
    {
        OpenFileDialog dlg = new OpenFileDialog();
        dlg.Title = "platzierung.csv aus dem Overlay-Paket wählen";
        dlg.Filter = "Platzierungsliste (*.csv)|*.csv";
        if (dlg.ShowDialog() != DialogResult.OK) return;
        string dir = Path.GetDirectoryName(dlg.FileName);
        CultureInfo inv = CultureInfo.InvariantCulture;
        double fps = 60000.0 / 1001.0;
        Timecode offset = vegas.Transport.CursorPosition;

        // Spuren anlegen: Tabelle ganz oben, darunter "Jetzt im Test", darunter Produktleiste
        string[] order = { "produktleiste", "jetzt_im_test", "tabelle" };
        string[] titel = { "Overlay: Produktleiste", "Overlay: Jetzt im Test", "Overlay: Tabelle" };
        Dictionary<string, VideoTrack> spuren = new Dictionary<string, VideoTrack>();
        for (int i = 0; i < order.Length; i++)
        {
            VideoTrack tr = new VideoTrack(vegas.Project, 0, titel[i]);
            vegas.Project.Tracks.Add(tr);
            spuren[order[i]] = tr;
        }

        int ok = 0; List<string> fehler = new List<string>();
        foreach (string raw in File.ReadAllLines(dlg.FileName))
        {
            string line = raw.Trim();
            if (line.StartsWith("# fps="))
            {
                fps = double.Parse(line.Substring(6), inv); continue;
            }
            if (line.Length == 0 || line.StartsWith("#") || line.StartsWith("ebene;")) continue;
            string[] p = line.Split(';');
            try
            {
                string ebene = p[0];
                double start = double.Parse(p[1], inv), dauer = double.Parse(p[2], inv);
                string pfad = Path.Combine(dir, p[4].Replace('/', Path.DirectorySeparatorChar));
                int bilder = int.Parse(p[5], inv);
                Media media = (p[3] == "sequenz")
                    ? vegas.Project.MediaPool.AddImageSequence(pfad, bilder, fps)
                    : new Media(pfad);
                VideoStream vs = (VideoStream)media.GetVideoStreamByIndex(0);
                vs.AlphaChannel = VideoAlphaType.Straight;
                VideoEvent ev = spuren[ebene].AddVideoEvent(offset + Timecode.FromSeconds(start), Timecode.FromSeconds(dauer));
                ev.AddTake(vs);
                ev.ResampleMode = VideoResampleMode.Disable;
                ok++;
            }
            catch (Exception e)
            {
                fehler.Add(line + "  ->  " + e.Message);
            }
        }
        string msg = ok + " Overlay-Teile eingefügt.";
        if (fehler.Count > 0) msg += "\n\nFehler bei " + fehler.Count + " Zeilen:\n" + string.Join("\n", fehler.ToArray());
        MessageBox.Show(msg, "Overlays einfügen");
    }
}
