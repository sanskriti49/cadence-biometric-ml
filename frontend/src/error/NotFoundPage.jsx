import { Link, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth.js";
import PublicHeader from "../components/PublicHeader.jsx";
import ErrorScene from "./ErrorScene.jsx";

export default function NotFoundPage() {
  const session = useAuth();
  const navigate = useNavigate();
  // The first page of a visit has nothing of ours to go back to.
  const cameFromHere = useLocation().key !== "default";
  return (
    <ErrorScene word="404" round={1} title="This page isn’t here." header={<PublicHeader />}>
      <p className="lost-lead">The link may be old or mistyped. Copycat is covering for it, badly.</p>
      <div className="lost-actions">
        <Link className="public-button public-button-primary" to={session ? "/app" : "/"}>{session ? "Go to your desk" : "Go home"}</Link>
        {cameFromHere && <button type="button" className="public-button" onClick={() => navigate(-1)}>Go back</button>}
      </div>
    </ErrorScene>
  );
}
