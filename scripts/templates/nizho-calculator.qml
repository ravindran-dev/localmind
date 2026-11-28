pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: calculator
    title: "Calculator"
    width: 360
    height: 430
    minimumWidth: 300
    minimumHeight: 380
    visible: true
    Component.onCompleted: panel.forceActiveFocus()

    property string displayText: "0"
    property real operand: 0
    property string pending: ""
    property bool startNext: false
    property bool failed: false

    function reset() {
        displayText = "0"
        operand = 0
        pending = ""
        startNext = false
        failed = false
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
                startNext = true
            }
        } else if (/^[0-9.]$/.test(key)) {
            if (startNext)
                displayText = "0"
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
        anchors.margins: 16
        spacing: 10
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

        Frame {
            Layout.fillWidth: true
            Layout.minimumHeight: 82
            Label {
                anchors.fill: parent
                text: calculator.displayText
                horizontalAlignment: Text.AlignRight
                verticalAlignment: Text.AlignVCenter
                font.pixelSize: calculator.failed ? 21 : 34
                fontSizeMode: Text.Fit
                minimumPixelSize: 14
                Accessible.name: "Result"
                Accessible.description: text
            }
        }

        GridLayout {
            columns: 4
            Layout.fillWidth: true
            Layout.fillHeight: true
            rowSpacing: 6
            columnSpacing: 6

            Repeater {
                model: ["AC", "⌫", "±", "÷", "7", "8", "9", "×", "4", "5", "6", "−",
                        "1", "2", "3", "+", "0", ".", "="]
                delegate: Button {
                    required property string modelData
                    Layout.columnSpan: modelData === "0" ? 2 : 1
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: 34
                    text: modelData
                    highlighted: modelData === "="
                    Accessible.name: ({"AC": "Clear", "⌫": "Backspace", "±": "Change sign", "÷": "Divide",
                                       "×": "Multiply", "−": "Subtract", "+": "Add", "=": "Equals"})[modelData]
                                     || modelData
                    onClicked: calculator.press(modelData)
                }
            }
        }
    }
}
