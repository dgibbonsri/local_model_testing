"""Explanations shown when the pointer rests on something.

Both lists are per part of the app: the name of the page or window class, or "" for everywhere. The innermost part
that knows a text wins. Controls without a text of their own, such as fields, get theirs with ui.tip where they are made.
"""
from __future__ import annotations

import re

# Text of a button or checkbox -> what it does. Numbers are written as #, and "# models" as "# model".
CONTROLS = {
    "": {
        "Stop": "Stops as soon as possible. What is finished is kept.",
        "Close": "Closes this window.",
        "Cancel": "Closes this window without changing anything.",
        "Save": "Saves this and closes the window.",
        "Undo": "Puts back what was there before the last change.",
        "Auto-tune…": "Finds the fastest settings for the selected model by trying several. Shows the tests first.",
        "Test full context…": "Fills the whole context of one or more models with text, to see whether they crash, forget or "
                              "get slow.",
        "Tick a model to start": "Tick at least one model in the list first.",
    },
    "LauncherApp": {
        "Home": "This computer, your apps and models at a glance, and what is worth doing next.",
        "Models": "Install, download and remove models.",
        "Model Tuning": "Settings that make models faster or give them more context.",
        "Pi": "Models, packages and skills of the Pi coding agent.",
        "Refresh": "Asks Ollama again which models it has (F5).",
        "Find max context…": "Tests one model with several context sizes, to find the largest that works on this computer.",
        "Programs": "Install or update Ollama, Python, Node.js and Pi.",
        "Server settings": "Settings of Ollama itself, which apply to every model, where Pi keeps its files, and Node.js' certificates.",
        "Read me": "How everything in this app works.",
        "Compare thinking…": "Asks the same questions with each thinking level, to see whether thinking gives better answers.",
        "Apply": "Stores these values in the model, so every program uses them. Undo puts the old ones back.",
        "Undo": "Puts back the settings this model had before the last change.",
        "Apply recommended": "Stores the recommended settings in the selected model.",
        "Why these settings?": "Explains the recommendation and shows the tests behind it.",
        "Let Ollama decide": "Takes the stored settings away. The context stays, because Ollama can't forget one.",
        "Save as Ollama model…": "Makes a copy of the model with these settings, under a new name. The original doesn't change.",
        "Apply recommended to all…": "Stores the recommended settings in every model that has others now. Shows what changes first.",
        "Undo for # model": "Puts back the settings of all models that were changed together last.",
        "Tune the rest…": "Finds the fastest settings for the models that need it. They are ticked for you, and you can change that. "
                          "Can take hours.",
        "Delete tuning results…": "Lets you choose models whose measurements are deleted. Their settings stay as they are.",
        "Auto-tune several…": "Finds the fastest settings for several models, one after another. Can take hours.",
    },
    "ServerPage": {
        "Apply # suggested value": "Changes these server settings to the suggested values and restarts Ollama.",
        "Change Pi's folders…": "Chooses where Pi keeps its settings and chats.",
        "Let Node.js, Pi and npm accept any certificate (NODE_TLS_REJECT_UNAUTHORIZED=0). Less safe.":
            "A last resort, for when downloads still fail with a certificate error on a network where a company checks all "
            "traffic. Others could then read or change that traffic.",
    },
    "ProgramsPage": {
        "Download": "Downloads the installer of the selected program, without installing it.",
        "Download all": "Downloads the installers of all programs, without installing them.",
        "Install": "Downloads the selected program and installs it.",
        "Update": "Installs the newest version of the selected program.",
        "Install downloaded": "Installs the selected one from its downloaded copy. No internet is needed.",
        "Delete…": "Deletes the selected download. What is installed stays.",
    },
    "ModelsPage": {
        "Install": "Downloads the model with this name and installs it in Ollama.",
        "Download": "Saves a copy of the model for computers without internet. Doesn't install it here.",
        "Browse models online": "Opens the list of models on ollama.com in your browser.",
        "Recommended": "Models that suit this computer.",
        "Installed": "Models that Ollama has now.",
        "Downloaded": "Copies for computers without internet, for example on a USB stick.",
        "Remove…": "Removes the selected model from Ollama and frees its disk space. Asks first.",
        "Add to Pi": "Lets the Pi coding agent use the selected model.",
        "Hide Chinese models": "Leaves out models from makers based in China.",
        "Show Chinese models": "Also lists models from makers based in China.",
        "Install downloaded": "Installs the selected one from its downloaded copy. No internet is needed.",
        "Change folder…": "Chooses where the copies are, for example on a USB stick.",
        "Delete…": "Deletes the selected download. What is installed stays.",
    },
    "PiPage": {
        "Pi's website": "Opens pi.dev in your browser.",
        "Check for updates": "Looks for newer versions of Pi and its packages.",
        "Install Pi": "Installs Pi for your account, without admin rights. Downloads it first if there is no copy yet.",
        "Download": "Saves a copy for computers without internet. Doesn't install it here.",
        "Update Pi": "Installs the newest version of Pi. Close Pi first.",
        "Open settings folder": "Opens the folder where Pi keeps its models, packages, skills and logins.",
        "Open models.json": "Opens Pi's list of servers and models, in the program your computer uses for .json files. "
                            "It can contain tokens, so be careful with sharing it.",
        "Models": "The models Pi can use.",
        "Ollama": "Models from Ollama on this app's address.",
        "Other servers": "Servers such as llama.cpp, LM Studio or vLLM.",
        "Packages": "Extensions that give Pi new abilities.",
        "Skills": "Instructions that teach Pi how to do a certain job.",
        "Installed": "What Pi has now.",
        "Find new": "Search online for more.",
        "Downloaded": "Copies of Pi, packages and skills for computers without internet.",
        "Change folder…": "Chooses where the copies are. It is the same folder as for models.",
        "Add to Pi": "Lets Pi use the selected model. Asks how much context it gets.",
        "Make default": "New Pi sessions start with the selected model.",
        "Change context…": "Changes how much Pi may send to the selected model at once.",
        "Remove": "Takes the selected model out of Pi. It stays installed in Ollama.",
        "Add all…": "Adds every installed model that Pi doesn't have yet.",
        "Set all contexts…": "Chooses the context of all models in Pi together, also in Ollama, so that nothing gets lost.",
        "Add server…": "Adds another server with models, such as llama.cpp or LM Studio.",
        "Change…": "Changes the address, token or models of the selected server.",
        "Web page": "Opens the page of the selected one in your browser.",
        "Update": "Installs the newest version of the selected one.",
        "Update all": "Installs the newest version of everything in this list.",
        "Remove…": "Removes the selected one from Pi. Asks first.",
        "Search": "Searches online for the words on the left (Enter).",
        "Install": "Installs the selected one in Pi. Asks first: it can do anything on your computer that you can.",
        "Open folder": "Opens the folder with the files of the selected skill.",
        "Download Pi": "Downloads the newest Pi, for the chosen kind of computer.",
        "Download my packages": "Downloads all your packages from npm.",
        "Download my skills": "Saves a copy of your own skills in the download folder.",
        "Install all": "Installs everything in the folder that this computer can use and doesn't have yet.",
    },
    "HomePage": {
        "Check for updates": "Looks for newer versions of these apps.",
        "Install": "Goes to where you can install it.",
        "Update": "Goes to where you can update it.",
        "Manage": "Goes to the page where you can change this.",
        "Web page": "Opens the download page in your browser.",
        "Open": "Opens the folder with Pi's settings.",
        "Change": "Goes to the models that Pi can use.",
        "Change…": "Chooses where Pi keeps its settings and chats.",
        "Server settings": "Goes to the settings of Ollama itself.",
        "Auto-tune…": "Finds the fastest settings for the selected model with the context it has now.",
        "Change context…": "Goes to the selected model on the Pi page, where you can change its context.",
        "Model Tuning": "Goes to the settings of the selected model.",
        "Apply fastest": "Stores the fastest settings that auto-tune measured for this context in the model.",
        "Undo": "Puts back the settings the selected model had before the last change.",
        "Why?": "Explains the settings of the selected model and shows the tests behind them.",
        "Set up a model…": "Installs a model, finds good settings and adds it to Pi, in one go.",
    },
    "TuneOptions": {
        "GPU layers": "Tries different amounts of the model on the GPU.",
        "CPU threads": "Tries different numbers of CPU threads.",
    },
    "PlanBox": {
        "Add": "Adds a test with this value to the list.",
        "Undo changes": "Goes back to the tests the app planned.",
    },
    "AutoTuneDialog": {
        "Start": "Does the ticked tests from top to bottom. Avoid heavy work meanwhile.",
        "Start again": "Does the ticked tests again.",
        "Apply selected settings": "Stores the settings of the selected row in the model.",
        "Tests": "The tests this will do, with their results.",
        "Saved results": "What earlier auto-tunes of this model found.",
    },
    "AutoTuneManyDialog": {
        "Not tuned yet": "Ticks only the models without a usable result for the context they need.",
        "Auto-tune # model": "Tunes the ticked models one after another.",
        "Skip this model": "Goes on with the next model.",
        "Apply best settings to # model": "Stores the best settings found here in these models.",
        "change all ticked models": "On: changes to use, context and tests apply to all ticked models. Off: only to the selected one.",
    },
    "FullContextDialog": {
        "Test # model": "Tests the ticked models one after another.",
        "Apply these settings": "Stores the tested settings of the selected row in the model.",
    },
    "MaxContextDialog": {
        "Skip larger sizes after one fails": "Saves time: if a size doesn't work, larger ones usually don't either.",
        "Only untested": "Ticks only the sizes without a saved result.",
        "Test # size": "Tests the ticked sizes, smallest first.",
        "Tick a size to start": "Tick at least one context size in the list first.",
        "Apply #": "Stores the context of the selected row in the model, with the settings it was tested with.",
    },
    "GuidedDialog": {
        "Chat": "Normal conversations. Needs little context, so it is the fastest.",
        "Coding with Pi": "Needs more context, for files and the output of commands.",
        "Best answers": "Hard questions, where thinking longer is fine.",
        "Long documents": "Room for about 25 pages at once.",
        "Set up": "Does the steps in the list below.",
        "Set up again": "Does the steps again.",
        "Try again": "Goes on where it stopped. What is done is skipped.",
        "Test settings to find the best (otherwise they are estimated)":
            "Testing takes minutes, but the result is measured on this computer. An estimate is ready at once.",
    },
    "ThinkingDialog": {
        "Start": "Asks the questions with every thinking level.",
        "Test again": "Asks the questions again and replaces the saved result.",
        "Use this level in Pi": "Pi starts this model with the selected thinking level.",
    },
    "DeleteResultsDialog": {
        "Delete results of # model": "Deletes the measurements of the ticked models. This can't be undone.",
    },
    "ApplyDialog": {
        "Apply to # model": "Stores the new settings in the ticked models.",
    },
    "ServerDialog": {
        "Show": "Shows the token as readable text.",
        "Get list from server": "Asks the server which models it has, and fills them in below.",
        "Images": "The model can look at pictures.",
        "Thinking": "The model can think before it answers.",
        "Remove": "Takes the selected model out of this list.",
        "Add / change": "Puts the model on the left in the list, or changes it.",
    },
    "ContextDialog": {
        "Store it in Ollama too, with the best known threads and GPU layers (recommended)":
            "Keeps Pi and Ollama at the same context, so nothing Pi sends gets lost.",
    },
    "FoldersDialog": {
        "Use default": "Empties the box, so Pi uses its usual folder.",
        "Browse…": "Chooses a folder.",
    },
}

# Heading of a column -> what it means.
HEADINGS = {
    "": {
        "Good for": "What the model is best used for, from this app's own list. Copies count as the model they were "
                    "made from. — means it isn't on the list.",
        "Can do": "What it handles besides text: calling tools, reading images, hearing audio, thinking before it answers.",
        "Released": "When the model came out. ~ means about: when its Hugging Face page was made.",
        "Country": "Where the maker of the original model is based.",
        "Size (b)": "Billions of parameters. More usually means better answers, but slower.",
        "Params": "Number of parameters. More usually means better answers, but slower.",
        "Quantization": "How far the weights were compressed. Fewer bits are smaller and faster, but less exact.",
        "Size (GB)": "Size on disk. It needs at least this much memory to run.",
        "Tok/s": "Tokens written per second, about 3/4 of a word each: the middle run of each prompt, averaged.",
        "Tokens/sec": "Tokens written per second, about 3/4 of a word each. In Pi: at its context size if auto-tune "
                      "tried that, or else with the best settings.",
        "In use": "Stored in the model, for every program: ctx = context size, gpu = layers on the GPU, threads = CPU "
                  "threads. What is not listed, Ollama decides.",
        "Based on": "Measured by auto-tune, or estimated from the model's size and this computer.",
        "Context used": "Estimated tokens this package adds to every request, before you type anything.",
        "Left for the chat": "Context minus what Pi, your packages and skills use by themselves (estimate).",
        "Context": "Tokens Pi may send to the model at once.",
        "Context in use": "Tokens the model reads at most when a program doesn't ask for another number, as Pi doesn't.",
        "CPU threads": "Stored in the model, for every program. auto = Ollama decides.",
        "GPU layers": "Layers of the model on the GPU, stored in the model, for every program. auto = Ollama decides.",
        "Model": "Name of the model in Ollama. Click a heading to sort by it, and again to turn the order around.",
        "Status": "How it stands now.",
        "Note": "Remarks and warnings.",
        "Used for": "What you use the model for. It decides how much context it needs, and which settings are best.",
        "Recommended": "Settings this app advises. Select a model to see the reasons.",
        "Reading": "Tokens read per second. Matters most with long text.",
        "Turn (s)": "Seconds for a typical turn: reading the new text and writing the reply. Less is better.",
        "Tok/s when full": "Tokens written per second while the context is full. Usually slower than when it is empty.",
        "Tested": "When this was tested.",
        "Test": "What this test tries.",
        "Result": "How the test went.",
        "Expected speed": "Estimated from the size of the model and this computer.",
        "On this computer": "How it should run here, given its size and your memory.",
        "Size (MB)": "Size of the file or folder on disk.",
        "Version": "Which version this is.",
        "What it does": "Its own short description, or this app's.",
        "Images": "Whether the model can look at pictures.",
        "Thinking": "Whether the model can think before it answers.",
    },
    "LauncherApp": {
        "Status": "Whether the model uses the fastest settings that auto-tune found.",
    },
    "ServerPage": {
        "Setting": "Name of the environment variable that Ollama reads.",
        "Current value": "What Ollama uses now. default = not set.",
        "Suggested": "What this app advises for this computer.",
        "What it does": "What the setting changes.",
    },
    "HomePage": {
        "Tok/s": "Tokens written per second, about 3/4 of a word each, with the settings in use.",
        "Status": "Whether auto-tune found these settings to be the fastest.",
        "In memory now": "How much memory the model takes at this moment. Empty = not loaded.",
    },
    "ModelsPage": {
        "Status": "Whether you have it already.",
    },
    "ProgramsPage": {
        "On this computer": "The version that is installed now.",
        "Status": "Whether a copy is in the download folder.",
        "Program": "Programs that this app or Pi needs.",
        "Newest": "The newest version online.",
        "Downloaded": "The version in the download folder.",
    },
    "PiPage": {
        "Name": "Pi, a package or a skill.",
        "In Pi": "✓ = Pi can use it. ★ = new Pi sessions start with it. — = not in Pi.",
        "Name in Pi": "What Pi calls this server.",
        "Address": "Where the server answers.",
        "API": "The language the server speaks.",
        "Token": "How Pi proves that it may use the server.",
        "Models": "Models that Pi can use from this server. ★ = new Pi sessions start with it.",
        "Package": "Name of the package on npm, or where it came from.",
        "Skill": "Name of the skill. Pi picks the right one by its description.",
        "From": "Where the skill came from.",
        "GitHub repository": "Where the skill is published.",
        "Installs": "How often it was installed. More users is a good sign, not a guarantee.",
        "Downloads/month": "How often it was downloaded from npm. More users is a good sign, not a guarantee.",
        "Updated": "When the newest version came out.",
        "By": "Who published it on npm.",
        "For": "The kind of computer this copy is for.",
        "What it is": "Its own short description.",
        "Status": "Whether it is installed and up to date.",
    },
    "AutoTuneDialog": {"Tok/s": "Tokens written per second, about 3/4 of a word each, in this test."},
    "PlanBox": {
        "Tok/s": "Tokens written per second, about 3/4 of a word each, in this test.",
        "Status": "How the test is going, and which one is the best choice.",
    },
    "AutoTuneManyDialog": {
        "Context": "Tokens the model needs to read at once. Select the model to change it below.",
        "Best settings": "The fastest settings known now.",
        "Tok/s": "Tokens written per second with the best settings.",
        "Status": "Whether the model was tuned for this context, and progress.",
    },
    "FullContextDialog": {"Result": "Whether it worked, and how many of the hidden facts the model found."},
    "MaxContextDialog": {
        "Context": "Tokens the model may read at once in this test.",
        "Result": "Whether it worked, and how many of the hidden facts the model found.",
    },
    "GuidedDialog": {
        "Step": "What will be done, from top to bottom.",
        "About": "What this step means for the chosen model.",
        "Status": "Whether you have the model, or how the step is going.",
    },
    "ThinkingDialog": {
        "Thinking": "How long the model may think before it answers.",
        "Right answers": "How many of the questions it got right. One more or less can be chance.",
        "Seconds an answer": "How long you wait for a complete answer, on average.",
        "Tokens an answer": "How much it writes per answer, including the thinking.",
        "Status": "Progress of the test.",
    },
    "WhyDialog": {
        "Timed by auto-tune": "Settings that auto-tune tried with this model.",
        "Tok/s": "Tokens written per second, about 3/4 of a word each, in this test.",
        "On the GPU": "Share of the model in GPU memory. The rest runs on the CPU, which is slower.",
    },
    "DeleteResultsDialog": {
        "Auto-tune": "How many settings auto-tune tried, and when.",
        "Full context": "Saved tests with a full context, also from Find max context.",
        "Thinking": "Whether its thinking levels were compared.",
    },
    "ApplyDialog": {
        "Now": "Settings stored in the model now.",
        "New": "Settings it gets if you apply.",
        "Note": "What to watch out for. Models with a warning start unticked.",
    },
}


def _parts(widget):
    """The pages and windows a widget is in, from the inside out, then ""."""
    while widget is not None:
        yield type(widget).__name__
        widget = widget.master
    yield ""


def _find(tips: dict, widget, text: str) -> str:
    return next((tips[part][text] for part in _parts(widget) if text in tips.get(part, ())), "")


def heading(widget, text: str) -> str:
    return _find(HEADINGS, widget, text) if text else ""


def control(widget, text: str) -> str:
    counted = re.sub(r"\d[\d,]*", "#", text)
    tip = next(filter(None, (_find(CONTROLS, widget, t) for t in (text, counted, counted.removesuffix("s")))), "")
    if not tip and " #" in counted:  # a button for the ticked rows, such as Remove 3…
        tip = _find(CONTROLS, widget, counted.replace(" #", "", 1))
        tip = tip and f"{tip} Does this for all ticked ones."
    return tip
