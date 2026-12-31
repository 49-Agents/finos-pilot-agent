// The part that acts: tours, pressing and typing for the user, and the question before anything changes.

import * as beside from "./beside.js";
import { click } from "./click.js";
import { confirm } from "./confirm.js";
import { asDeed, watchPointer } from "./deed.js";
import { fill } from "./fill.js";
import * as invitation from "./invite.js";
import * as hand from "./press.js";
import * as question from "./question.js";
import { startTour, watchTours } from "./tour.js";
import * as tourcard from "./tourcard.js";
import { watchTyping } from "./typing.js";

export function start(core) {
  const { registerCommand, root, services } = core;
  root.styles(beside.css + question.css + tourcard.css + hand.css, "high");
  root.styles(beside.css + invitation.css, "low");
  watchTyping();
  watchPointer();

  registerCommand("tour", startTour, { needs: ["page.router", "page.workarea"] });
  registerCommand("click", asDeed(click), { needs: ["page.workarea"] });
  registerCommand("fill", asDeed(fill), { needs: ["page.workarea"] });
  registerCommand("confirm", confirm, { needs: ["chat.panel"] });

  services.box.offer?.(invitation.offer);
  watchTours();
  invitation.invite().catch((error) => console.error("[our-agent] the invitation:", error));
}
