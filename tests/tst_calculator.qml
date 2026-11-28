import QtQuick
import QtTest

TestCase {
    id: suite
    name: "Calculator"
    when: windowShown
    property var fixture

    function initTestCase() {
        fixture = Qt.createComponent(Qt.resolvedUrl("../scripts/templates/nizho-calculator.qml"))
        tryCompare(fixture, "status", Component.Ready)
    }

    function evaluate(keys) {
        const app = createTemporaryObject(fixture, suite, {visible: false})
        verify(app)
        for (const key of keys)
            app.press(key)
        return app
    }

    function test_arithmetic() {
        compare(evaluate(["1", "2", "×", "3", "="]).displayText, "36")
        compare(evaluate(["2", "+", "3", "×", "4", "="]).displayText, "20")
        compare(evaluate(["8", "÷", "2", "=", "−", "1", "="]).displayText, "3")
    }

    function test_decimal_and_editing() {
        compare(evaluate([".", "1", ".", "+", ".", "2", "="]).displayText, "0.3")
        compare(evaluate(["8", "1", "⌫", "±"]).displayText, "-8")
    }

    function test_divide_by_zero_and_recovery() {
        const app = evaluate(["9", "÷", "0", "="])
        compare(app.displayText, "Cannot divide by zero")
        app.press("5")
        compare(app.displayText, "5")
        app.press("AC")
        compare(app.displayText, "0")
    }

    function test_keyboard() {
        const app = createTemporaryObject(fixture, suite)
        app.requestActivate()
        tryCompare(app, "active", true)
        tryVerify(() => app.activeFocusItem && app.activeFocusItem.activeFocus)
        // Let the offscreen platform complete the window activation before injecting keys.
        wait(100)
        keyClick(Qt.Key_2)
        keyClick(Qt.Key_Plus)
        keyClick(Qt.Key_3)
        keyClick(Qt.Key_Return)
        compare(app.displayText, "5")
        keyClick(Qt.Key_Escape)
        compare(app.displayText, "0")
    }
}
