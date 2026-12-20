pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ApplicationWindow {
    id: calculator
    title: "LocalMind Calculator"
    width: 316
    height: showHistory ? 620 : 514
    minimumWidth: 316
    maximumWidth: 316
    minimumHeight: showHistory ? 620 : 514
    maximumHeight: showHistory ? 620 : 514
    flags: Qt.FramelessWindowHint | Qt.Dialog
    color: "transparent"
    visible: true

    Component.onCompleted: panel.forceActiveFocus()

    // ------------------------------------------------------------------ palette
    readonly property color bgCard: "#0E0E10"
    readonly property color rimColor: "#24FFFFFF"
    readonly property color topSpecular: "#18FFFFFF"
    readonly property color fg: "#FFFFFF"
    readonly property color fgMuted: "#9E9EA6"
    readonly property color fgFaint: "#6C6C73"

    readonly property color keyDigit: "#2C2C30"
    readonly property color keyDigitHover: "#3D3D43"
    readonly property color keyDigitDown: "#4E4E56"

    readonly property color keyUtil: "#54545A"
    readonly property color keyUtilHover: "#66666E"
    readonly property color keyUtilDown: "#787882"

    readonly property color keyAccent: "#FF9F0A"
    readonly property color keyAccentHover: "#FFB340"
    readonly property color keyAccentDown: "#E08900"

    readonly property color danger: "#FF6961"

    // ------------------------------------------------------------------ state
    property string displayText: "0"
    property real operand: 0
    property string pending: ""
    property bool startNext: false
    property bool failed: false
    property string expression: ""
    property bool showHistory: false
    property bool copiedVisible: false
    property var history: []

    readonly property bool hasInput: displayText !== "0" || pending !== "" || expression !== "" || failed

    function reset() {
        displayText = "0"
        operand = 0
        pending = ""
        startNext = false
        failed = false
        expression = ""
    }

    function formatNumber(raw) {
        if (failed || raw === "" || raw === "NaN" || raw === "Infinity")
            return raw
        if (raw.includes("e") || raw.includes("E"))
            return raw
        const neg = raw.startsWith("-")
        const body = neg ? raw.slice(1) : raw
        const parts = body.split(".")
        const intPart = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",")
        return (neg ? "−" : "") + intPart + (parts.length > 1 ? "." + parts[1] : "")
    }

    function compute(op, left, right) {
        switch (op) {
        case "+": return left + right
        case "−": return left - right
        case "×": return left * right
        case "÷": return left / right
        default: return right
        }
    }

    function cleanResult(value) {
        return String(Number(Number.prototype.toPrecision.call(value, 12)))
    }

    function livePreview() {
        if (failed || pending === "" || startNext)
            return ""
        const val = Number(displayText)
        if (!Number.isFinite(val))
            return ""
        const r = compute(pending, operand, val)
        if (!Number.isFinite(r))
            return ""
        return "= " + formatNumber(cleanResult(r))
    }

    function pushHistory(expr, resultText) {
        history = [{ expr: expr, value: resultText }].concat(history).slice(0, 12)
    }

    function copyResult() {
        if (failed)
            return
        clipboardHelper.text = displayText
        clipboardHelper.selectAll()
        clipboardHelper.copy()
        copiedVisible = true
        copiedTimer.restart()
    }

    Timer {
        id: copiedTimer
        interval: 1200
        onTriggered: calculator.copiedVisible = false
    }

    function finish() {
        const value = Number(displayText)
        if (pending === "")
            return
        const exprText = formatNumber(String(operand)) + " " + pending + " " + formatNumber(displayText)
        const result = compute(pending, operand, value)
        expression = exprText
        if (!Number.isFinite(result)) {
            failed = true
            displayText = pending === "÷" && value === 0 ? "Error" : "Overflow"
        } else {
            const clean = cleanResult(result)
            displayText = clean
            pushHistory(exprText, clean)
        }
        pending = ""
        startNext = true
    }

    function press(key) {
        if (key === "AC" || key === "C") {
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
                displayText = cleanResult(-Number(displayText))
            }
        } else if (key === "%") {
            const value = Number(displayText)
            const scaled = (pending === "+" || pending === "−")
                ? operand * (value / 100)
                : value / 100
            if (Number.isFinite(scaled)) {
                displayText = cleanResult(scaled)
                startNext = false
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
                expression = formatNumber(String(operand)) + " " + pending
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
            } else if (key !== "." && displayText.replace(/[^0-9]/g, "").length < 11) {
                if (displayText === "-0")
                    displayText = "-" + key
                else
                    displayText = displayText === "0" ? key : displayText + key
            }
        }
    }

    TextInput {
        id: clipboardHelper
        visible: false
    }

    // ------------------------------------------------------------------ card
    Rectangle {
        id: card
        anchors.fill: parent
        radius: 28
        color: calculator.bgCard
        border.width: 1
        border.color: calculator.rimColor
        clip: true

        // Top specular rim
        Rectangle {
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: 32
            anchors.rightMargin: 32
            anchors.topMargin: 1
            height: 1
            color: calculator.topSpecular
        }

        ColumnLayout {
            id: panel
            anchors.fill: parent
            anchors.leftMargin: 18
            anchors.rightMargin: 18
            anchors.topMargin: 14
            anchors.bottomMargin: 18
            spacing: 0
            focus: true

            Keys.onPressed: function(event) {
                if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_C) {
                    calculator.copyResult()
                    event.accepted = true
                    return
                }
                if (event.key === Qt.Key_Escape) {
                    if (calculator.hasInput)
                        calculator.reset()
                    else
                        calculator.close()
                    event.accepted = true
                    return
                }
                if (event.key === Qt.Key_H) {
                    calculator.showHistory = !calculator.showHistory
                    event.accepted = true
                    return
                }
                if (event.key === Qt.Key_Q) {
                    calculator.close()
                    event.accepted = true
                    return
                }
                const actions = {
                    [Qt.Key_Plus]: "+", [Qt.Key_Minus]: "−", [Qt.Key_Asterisk]: "×", [Qt.Key_Slash]: "÷",
                    [Qt.Key_Percent]: "%", [Qt.Key_Period]: ".", [Qt.Key_Comma]: ".",
                    [Qt.Key_Equal]: "=", [Qt.Key_Return]: "=", [Qt.Key_Enter]: "=",
                    [Qt.Key_Backspace]: "⌫", [Qt.Key_Delete]: "AC"
                }
                const key = event.key >= Qt.Key_0 && event.key <= Qt.Key_9
                    ? String(event.key - Qt.Key_0)
                    : actions[event.key]
                if (key !== undefined) {
                    calculator.press(key)
                    event.accepted = true
                }
            }

            // -------------------------------------------------- top drag bar
            Item {
                Layout.fillWidth: true
                Layout.preferredHeight: 32

                RowLayout {
                    anchors.fill: parent
                    spacing: 8

                    Button {
                        id: closeButton
                        Layout.preferredWidth: 32
                        Layout.preferredHeight: 32
                        hoverEnabled: true
                        focusPolicy: Qt.TabFocus
                        padding: 0
                        Accessible.name: "Close calculator"
                        onClicked: calculator.close()

                        ToolTip.delay: 550
                        ToolTip.visible: hovered
                        ToolTip.text: "Close calculator"

                        HoverHandler { cursorShape: Qt.PointingHandCursor }

                        background: Rectangle {
                            radius: width / 2
                            color: closeButton.down ? "#993B39"
                                : closeButton.hovered ? "#71302F" : calculator.keyDigit
                            border.width: closeButton.visualFocus ? 2 : 0
                            border.color: calculator.danger

                            Behavior on color { ColorAnimation { duration: 100 } }
                        }

                        contentItem: Item {
                            Rectangle {
                                anchors.centerIn: parent
                                width: 14
                                height: 2
                                radius: 1
                                rotation: 45
                                color: calculator.fg
                            }
                            Rectangle {
                                anchors.centerIn: parent
                                width: 14
                                height: 2
                                radius: 1
                                rotation: -45
                                color: calculator.fg
                            }
                        }
                    }

                    Item {
                        Layout.fillWidth: true
                        Layout.fillHeight: true

                        DragHandler {
                            target: null
                            onActiveChanged: if (active) calculator.startSystemMove()
                        }
                    }

                    // Subtle history button
                    Rectangle {
                        radius: 10
                        implicitHeight: 22
                        implicitWidth: histRow.implicitWidth + 12
                        color: calculator.showHistory
                            ? "#33FF9F0A"
                            : histArea.containsMouse ? "#1FFFFFFF" : "transparent"

                        Behavior on color { ColorAnimation { duration: 120 } }

                        RowLayout {
                            id: histRow
                            anchors.centerIn: parent
                            spacing: 4
                            Text {
                                text: "↺"
                                color: calculator.showHistory ? calculator.keyAccent : calculator.fgMuted
                                font.pixelSize: 12
                            }
                            Text {
                                text: calculator.history.length > 0 ? String(calculator.history.length) : "History"
                                color: calculator.showHistory ? calculator.keyAccent : calculator.fgMuted
                                font.pixelSize: 11
                                font.weight: Font.Medium
                            }
                        }

                        MouseArea {
                            id: histArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: calculator.showHistory = !calculator.showHistory
                        }
                    }
                }
            }

            // -------------------------------------------------- expandable history
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: calculator.showHistory ? 92 : 0
                Layout.topMargin: calculator.showHistory ? 8 : 0
                visible: calculator.showHistory
                radius: 16
                color: "#14FFFFFF"
                border.width: 1
                border.color: "#16FFFFFF"
                clip: true

                ListView {
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 4
                    clip: true
                    model: calculator.history

                    delegate: Rectangle {
                        id: histItem
                        required property var modelData
                        width: ListView.view.width
                        height: 24
                        radius: 8
                        color: rowArea.containsMouse ? "#1AFFFFFF" : "transparent"

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            Text {
                                text: histItem.modelData.expr
                                color: calculator.fgFaint
                                font.pixelSize: 11
                                elide: Text.ElideLeft
                                Layout.fillWidth: true
                            }
                            Text {
                                text: "= " + calculator.formatNumber(histItem.modelData.value)
                                color: calculator.fg
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                        }

                        MouseArea {
                            id: rowArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                calculator.failed = false
                                calculator.displayText = histItem.modelData.value
                                calculator.pending = ""
                                calculator.startNext = true
                            }
                        }
                    }
                }

                Text {
                    anchors.centerIn: parent
                    visible: calculator.history.length === 0
                    text: "No history yet"
                    color: calculator.fgFaint
                    font.pixelSize: 12
                }
            }

            // -------------------------------------------------- open Apple-style display
            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 104

                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: calculator.copyResult()
                }

                ColumnLayout {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: 10
                    anchors.leftMargin: 4
                    anchors.rightMargin: 4
                    spacing: 0

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 18

                        Rectangle {
                            visible: calculator.copiedVisible
                            radius: 7
                            color: "#33FF9F0A"
                            implicitWidth: copiedLabel.implicitWidth + 10
                            implicitHeight: 18
                            Text {
                                id: copiedLabel
                                anchors.centerIn: parent
                                text: "Copied"
                                color: calculator.keyAccent
                                font.pixelSize: 10
                                font.weight: Font.DemiBold
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: calculator.expression
                            color: calculator.fgMuted
                            horizontalAlignment: Text.AlignRight
                            font.pixelSize: 16
                            elide: Text.ElideLeft
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 58
                        text: calculator.failed ? calculator.displayText : calculator.formatNumber(calculator.displayText)
                        color: calculator.failed ? calculator.danger : calculator.fg
                        horizontalAlignment: Text.AlignRight
                        verticalAlignment: Text.AlignBottom
                        font.pixelSize: calculator.failed ? 34 : 54
                        font.weight: Font.Light
                        fontSizeMode: Text.Fit
                        minimumPixelSize: 24
                        Accessible.role: Accessible.StaticText
                        Accessible.name: "Result"
                        Accessible.description: text
                    }

                    Text {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 16
                        text: calculator.livePreview()
                        color: calculator.fgFaint
                        horizontalAlignment: Text.AlignRight
                        font.pixelSize: 13
                    }
                }
            }

            // -------------------------------------------------- circular macOS keypad
            GridLayout {
                id: grid
                columns: 4
                Layout.alignment: Qt.AlignHCenter
                rowSpacing: 9
                columnSpacing: 11

                Repeater {
                    model: [
                        "AC", "⌫", "%", "÷",
                        "7",  "8", "9", "×",
                        "4",  "5", "6", "−",
                        "1",  "2", "3", "+",
                        "±",  "0", ".", "="
                    ]

                    delegate: Button {
                        id: keyButton
                        required property string modelData
                        readonly property bool isClear: modelData === "AC"
                        readonly property bool isEquals: modelData === "="
                        readonly property bool isOperator: "+−×÷".includes(modelData)
                        readonly property bool isUtility: ["AC", "⌫", "%"].includes(modelData)
                        readonly property bool isPending: isOperator && calculator.pending === modelData

                        Layout.preferredWidth: 62
                        Layout.preferredHeight: 62
                        Layout.minimumWidth: 62
                        Layout.maximumWidth: 62
                        Layout.minimumHeight: 62
                        Layout.maximumHeight: 62

                        text: isClear && calculator.hasInput ? "C" : modelData
                        hoverEnabled: true
                        focusPolicy: Qt.NoFocus
                        font.pixelSize: isUtility ? 20 : isOperator || isEquals ? 28 : 24
                        font.weight: isOperator || isEquals ? Font.Medium : Font.Normal

                        scale: down ? 0.92 : hovered ? 1.03 : 1.0
                        Behavior on scale {
                            NumberAnimation { duration: 85; easing.type: Easing.OutQuad }
                        }

                        background: Rectangle {
                            radius: 31
                            color: {
                                if (keyButton.isPending)
                                    return keyButton.down ? "#E5E5EA" : "#FFFFFF"
                                if (keyButton.isEquals || keyButton.isOperator)
                                    return keyButton.down ? calculator.keyAccentDown
                                        : keyButton.hovered ? calculator.keyAccentHover
                                        : calculator.keyAccent
                                if (keyButton.isUtility)
                                    return keyButton.down ? calculator.keyUtilDown
                                        : keyButton.hovered ? calculator.keyUtilHover
                                        : calculator.keyUtil
                                return keyButton.down ? calculator.keyDigitDown
                                    : keyButton.hovered ? calculator.keyDigitHover
                                    : calculator.keyDigit
                            }
                            Behavior on color { ColorAnimation { duration: 100 } }
                        }

                        contentItem: Text {
                            text: keyButton.text
                            font: keyButton.font
                            color: keyButton.isPending ? calculator.keyAccent : calculator.fg
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }

                        Accessible.name: ({
                            "AC": "Clear", "⌫": "Backspace", "%": "Percent", "±": "Change sign",
                            "÷": "Divide", "×": "Multiply", "−": "Subtract", "+": "Add", "=": "Equals"
                        })[modelData] || modelData

                        onClicked: calculator.press(modelData)
                    }
                }
            }
        }
    }
}
