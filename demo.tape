# Rendered with VHS: https://github.com/charmbracelet/vhs
#   vhs demo.tape

Output assets/demo.gif

Require questionair

Set Shell "bash"
Set FontSize 22
Set Width 1200
Set Height 640
Set Padding 20
Set Margin 30
Set MarginFill "#1e1b2e"
Set BorderRadius 10
Set WindowBar Colorful
Set Theme "Catppuccin Mocha"
Set TypingSpeed 60ms

# --- setup, not recorded ---
Hide
Type "clear"
Enter
Show

Type "questionair form examples/intake.json"
Sleep 400ms
Enter
Sleep 2.5s
Type "Talk"
Sleep 400ms
Enter
Sleep 1.5s
Type "More field examples"
Sleep 400ms
Enter
Sleep 5s

# --- hold the final frame so the loop reads well ---
Sleep 3s
