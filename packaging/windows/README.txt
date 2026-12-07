clipmind for Windows
====================

Clip, score and shortlist moments from YouTube streams.

1. Install Docker Desktop and start it once:
   https://www.docker.com/products/docker-desktop/
2. Double-click start.bat.
   The first start downloads the app (about 1 GB), which takes a few minutes.
   clipmind then opens in its own window, and a clipmind icon is added to the
   Desktop and the Start menu. Next time, just click the icon.
3. In clipmind: Settings > Speech & AI. Paste your two free API keys:
   Mistral     https://console.mistral.ai/api-keys
   AssemblyAI  https://www.assemblyai.com/dashboard/api-keys
   (Instead of Mistral you can pick another AI provider under AI provider
   and paste its key as AI API key.)

Closing the clipmind window stops clipmind. stop.bat also stops it.
If another app already uses clipmind's port (8765), clipmind picks the next
free port by itself and remembers it.
Your clips, settings and keys are in the data folder next to this file.
Approved clips are in data\approved.

Update: download the new version, unzip it, and copy your old data folder into it.

More: https://github.com/Paritsingla7/clipmind
