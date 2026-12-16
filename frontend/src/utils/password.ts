/**
 * Passwort-Regeln der Oberfläche.
 *
 * **Muss zu `PASSWORD_MIN_LENGTH` in `backend/app/schemas/user.py` passen.**
 * Die Zahl steht hier nur, damit Formulare die
 * Anforderung nennen können, statt den Nutzer erst ins Leere laufen zu lassen.
 * Verbindlich prüft weiterhin das Backend — weicht der Wert ab, kommt die
 * Ablehnung von dort mit klarer Begründung zurück.
 */
export const PASSWORD_MIN_LENGTH = 12;
