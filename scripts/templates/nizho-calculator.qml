pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ApplicationWindow {
    id: calculator
    title: "LocalMind Calculator"
    width: 384
    height: 504
    minimumWidth: 308
    minimumHeight: 412
    color: appearance.background
    visible: true
    Component.onCompleted: panel.forceActiveFocus()

    readonly property var appearance: ({
        "background": "#0e1724",
        "display": "#162437",
        "digits": "#1b2b3f",
        "utility": "#24374e",
        "operators": "#24374e",
        "accent": "#70e3ca",
        "spacing": 8,
        "radius": 12,
        "numberSize": 48
    })

    function ink(surface: color): color {
        function linear(channel) {
            return channel <= 0.04045 ? channel / 12.92 : Math.pow((channel + 0.055) / 1.055, 2.4)
        }
        const luminance = 0.2126 * linear(surface.r) + 0.7152 * linear(surface.g) + 0.0722 * linear(surface.b)
        return luminance > 0.179 ? Qt.rgba(0, 0, 0, 1) : Qt.rgba(1, 1, 1, 1)
    }

    property string displayText: "0"
    property real operand: 0
    property string pending: ""
    property bool startNext: false
    property bool failed: false
    property string expression: ""

    function reset() {
        displayText = "0"
        operand = 0
        pending = ""
        startNext = false
        failed = false
        expression = ""
    }

    function finish() {
        const value = Number(displayText)
        let result
        switch (pending) {
        case "+": result = operand + value; break
        case "−": result = operand - value; break
        case "×": result = operand * value; break
        case "÷": result = operand / value; break
        default: return
        }
        expression = operand + " " + pending + " " + displayText + " ="
        if (!Number.isFinite(result)) {
            failed = true
            displayText = pending === "÷" && value === 0 ? "Cannot divide by zero" : "Result out of range"
        } else {
            displayText = String(Number(Number.prototype.toPrecision.call(result, 12)))
        }
        pending = ""
        startNext = true
    }

    function press(key) {
        if (key === "AC") {
            reset()
            return
        }
        if (failed) {
            if (!/^[0-9.]$/.test(key))
                return
            reset()
        }
        if (key === "⌫") {
            if (!startNext)
                displayText = displayText.slice(0, -1).replace(/^-$|^$/, "0")
        } else if (key === "±") {
            if (startNext && pending !== "") {
                displayText = "-0"
                startNext = false
            } else if (Number(displayText) !== 0) {
                displayText = String(-Number(displayText))
            }
        } else if (key === "=") {
            if (!startNext)
                finish()
        } else if ("+−×÷".includes(key)) {
            if (pending !== "" && !startNext)
                finish()
            if (!failed) {
                operand = Number(displayText)
                pending = key
                expression = operand + " " + pending
                startNext = true
            }
        } else if (/^[0-9.]$/.test(key)) {
            if (startNext) {
                displayText = "0"
                if (pending === "")
                    expression = ""
            }
            startNext = false
            if (key === "." && !displayText.includes(".")) {
                displayText += "."
            } else if (key !== "." && displayText.length < 14) {
                if (displayText === "-0")
                    displayText = "-" + key
                else
                    displayText = displayText === "0" ? key : displayText + key
            }
        }
    }

    ColumnLayout {
        id: panel
        anchors.fill: parent
        anchors.margins: 18
        spacing: 12
        focus: true
        Keys.onPressed: function(event) {
            const actions = {
                [Qt.Key_Plus]: "+", [Qt.Key_Minus]: "−", [Qt.Key_Asterisk]: "×", [Qt.Key_Slash]: "÷",
                [Qt.Key_Period]: ".", [Qt.Key_Equal]: "=", [Qt.Key_Return]: "=", [Qt.Key_Enter]: "=",
                [Qt.Key_Backspace]: "⌫", [Qt.Key_Escape]: "AC"
            }
            const key = event.key >= Qt.Key_0 && event.key <= Qt.Key_9
                      ? String(event.key - Qt.Key_0) : actions[event.key]
            if (key !== undefined) {
                calculator.press(key)
                event.accepted = true
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 116
            Layout.minimumHeight: 84
            radius: calculator.appearance.radius + 4
            color: calculator.appearance.display
            border.color: Qt.tint(color, Qt.alpha(calculator.ink(color), 0.14))

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 3

                Text {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 22
                    text: calculator.expression
                    color: calculator.ink(calculator.appearance.display)
                    horizontalAlignment: Text.AlignRight
                    font.pixelSize: 16
                    elide: Text.ElideLeft
                }

                Text {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    text: calculator.displayText
                    color: calculator.ink(calculator.appearance.display)
                    horizontalAlignment: Text.AlignRight
                    verticalAlignment: Text.AlignVCenter
                    font.pixelSize: calculator.failed ? 20 : calculator.appearance.numberSize
                    fontSizeMode: Text.Fit
                    minimumPixelSize: 14
                    Accessible.role: Accessible.StaticText
                    Accessible.name: "Result"
                    Accessible.description: text
                }
            }
        }

        GridLayout {
            id: grid
            columns: 4
            Layout.fillWidth: true
            Layout.fillHeight: true
            rowSpacing: calculator.appearance.spacing
            columnSpacing: rowSpacing

            Repeater {
                model: ["AC", "⌫", "±", "÷", "7", "8", "9", "×", "4", "5", "6", "−",
                        "1", "2", "3", "+", "0", ".", "="]
                delegate: Button {
                    id: keyButton
                    required property string modelData
                    readonly property bool isEquals: modelData === "="
                    readonly property bool isOperator: "+−×÷".includes(modelData)
                    readonly property bool isUtility: ["AC", "⌫", "±"].includes(modelData)
                    readonly property bool isPending: isOperator && calculator.pending === modelData
                    readonly property color surface: {
                        const theme = calculator.appearance
                        if (isEquals || isPending)
                            return theme.accent
                        if (isOperator)
                            return theme.operators
                        return isUtility ? theme.utility : theme.digits
                    }
                    readonly property color foreground: calculator.ink(surface)
                    Layout.columnSpan: modelData === "0" ? 2 : 1
                    Layout.preferredWidth: (grid.width - 3 * grid.columnSpacing) / 4
                    Layout.preferredHeight: 56
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: 44
                    text: modelData
                    hoverEnabled: true
                    focusPolicy: Qt.TabFocus
                    font.pixelSize: isUtility ? 18 : 24
                    font.weight: Font.DemiBold

                    background: Rectangle {
                        radius: calculator.appearance.radius
                        color: {
                            const surface = keyButton.surface
                            const ink = keyButton.foreground
                            if (keyButton.down)
                                return Qt.tint(surface, Qt.alpha(ink, 0.12))
                            if (keyButton.hovered)
                                return Qt.tint(surface, Qt.alpha(ink, 0.06))
                            return surface
                        }
                        border.width: keyButton.visualFocus ? 2 : 0
                        border.color: keyButton.foreground
                    }
                    contentItem: Text {
                        text: keyButton.text
                        font: keyButton.font
                        color: keyButton.foreground
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    Accessible.name: ({"AC": "Clear", "⌫": "Backspace", "±": "Change sign", "÷": "Divide",
                                       "×": "Multiply", "−": "Subtract", "+": "Add", "=": "Equals"})[modelData]
                                     || modelData
                    onClicked: calculator.press(modelData)
                }
            }
        }
    }
}
